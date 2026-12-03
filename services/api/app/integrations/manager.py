"""Runs the enabled integrations of every organization and records how they are doing.

Every ``integration_status_interval_s`` (or straight after a change through the API) the
manager:

1. reads the integrations from the database and starts, restarts (configuration changed)
   or stops their connectors;
2. writes each running connector's status, last success, last error and counters, plus
   new events, back to the database.

Integrations of archived sites do not run. Run integrations in one API process only
(``INTEGRATIONS_ENABLED=false`` on the others), or every process connects separately;
duplicate readings would be discarded but external systems would see several clients.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy import select

from app.core.workers import beat
from app.db.session import get_sessionmaker
from app.integrations.config import config_errors, parse_config
from app.integrations.connectors import (
    Connector,
    ConnectorContext,
    MqttConnector,
    OpcuaConnector,
    ProbeResult,
    SimulatedConnector,
    source_name,
)
from app.integrations.secrets import ca_file_problem, secret_env_problem
from app.integrations.weather import WeatherSource
from app.integrations.webhooks import TargetError
from app.models import (
    Integration,
    IntegrationEvent,
    IntegrationKind,
    IntegrationStatus,
    Organization,
    Site,
)
from app.telemetry.ingest import IngestService
from app.telemetry.registry import MachineRegistry

logger = logging.getLogger(__name__)

CONNECTOR_CLASSES: dict[IntegrationKind, type[Connector]] = {
    IntegrationKind.MQTT: MqttConnector,
    IntegrationKind.OPCUA: OpcuaConnector,
    IntegrationKind.SIMULATED: SimulatedConnector,
    IntegrationKind.WEATHER: WeatherSource,
}


@dataclass
class _Running:
    connector: Connector
    task: asyncio.Task[None]
    fingerprint: str


def _fingerprint(integration: Integration, site_code: str) -> str:
    raw = json.dumps(
        [
            integration.config,
            integration.secret_env,
            integration.site_id and str(integration.site_id),
            site_code,
        ],
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


class IntegrationManager:
    def __init__(
        self,
        ingest: IngestService,
        registry: MachineRegistry,
        *,
        interval_s: float = 15.0,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.ingest = ingest
        self.registry = registry
        self.interval_s = interval_s
        self.http_transport = http_transport
        self.running: dict[uuid.UUID, _Running] = {}
        self._wake = asyncio.Event()

    # --- building connectors --------------------------------------------------------------

    def build(self, integration: Integration, site_code: str, org_slug: str) -> Connector:
        """A connector for an integration (raises ValueError on invalid configuration)."""
        if integration.site_id is None:
            raise ValueError("a site is required")
        if integration.secret_env:
            problem = secret_env_problem(integration.secret_env, org_slug)
            if problem is not None:
                raise ValueError(problem)
        ca_problem = ca_file_problem(integration.config.get("tls_ca_file"))
        if ca_problem is not None:
            raise ValueError(ca_problem)
        try:
            config = parse_config(integration.kind, integration.config)
        except ValidationError as exc:
            raise ValueError("; ".join(config_errors(exc))) from None
        ctx = ConnectorContext(
            integration_id=integration.id,
            name=integration.name,
            kind=integration.kind,
            organization_id=integration.organization_id,
            organization_slug=org_slug,
            site_id=integration.site_id,
            site_code=site_code,
            secret_env=integration.secret_env,
            config=config,
            ingest=self.ingest,
            registry=self.registry,
            http_transport=self.http_transport,
        )
        return CONNECTOR_CLASSES[integration.kind](ctx)

    async def test(self, integration: Integration, site_code: str, org_slug: str) -> ProbeResult:
        try:
            connector = self.build(integration, site_code, org_slug)
        except ValueError as exc:
            return ProbeResult(False, f"Invalid configuration: {exc}")
        try:
            await connector.vet_target()
        except TargetError as exc:
            return ProbeResult(False, str(exc))
        if integration.kind is IntegrationKind.SIMULATED:
            with contextlib.suppress(Exception):
                await self.registry.refresh()
        return await connector.test()

    # --- loop -----------------------------------------------------------------------------

    def request_sync(self) -> None:
        self._wake.set()

    async def run_forever(self) -> None:
        while True:
            try:
                await self.sync()
                beat("integrations")
            except Exception:
                logger.exception("Integration sync failed")
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(self.interval_s):
                    await self._wake.wait()

    async def sync(self) -> None:
        async with get_sessionmaker()() as session:
            rows = (
                await session.execute(
                    select(Integration, Site.code, Site.archived_at, Organization.slug)
                    .outerjoin(Site, Site.id == Integration.site_id)
                    .join(Organization, Organization.id == Integration.organization_id)
                )
            ).all()
            seen: set[uuid.UUID] = set()
            for integration, site_code, archived_at, org_slug in rows:
                seen.add(integration.id)
                should_run = integration.enabled and site_code is not None and archived_at is None
                current = self.running.get(integration.id)
                if not should_run:
                    if current is not None:
                        await self._stop(integration.id)
                        self._event(session, integration.id, "info", "stopped", "Stopped")
                    reason = None if integration.enabled else "Disabled"
                    if integration.enabled and archived_at is not None:
                        reason = "Site is archived"
                    integration.status = IntegrationStatus.DISABLED
                    integration.status_detail = reason
                    continue
                fingerprint = _fingerprint(integration, site_code)
                if current is not None and current.fingerprint != fingerprint:
                    await self._stop(integration.id)
                    self._event(
                        session,
                        integration.id,
                        "info",
                        "restarted",
                        "Configuration changed; restarting",
                    )
                    current = None
                if current is None:
                    current = self._start(session, integration, site_code, org_slug, fingerprint)
                if current is not None:
                    self._persist(session, integration, current.connector)
            for gone in set(self.running) - seen:
                await self._stop(gone)
            await session.commit()

    def _start(
        self,
        session: Any,
        integration: Integration,
        site_code: str,
        org_slug: str,
        fingerprint: str,
    ) -> _Running | None:
        try:
            connector = self.build(integration, site_code, org_slug)
        except ValueError as exc:
            message = f"Invalid configuration: {exc}"
            if integration.last_error != message:
                self._event(session, integration.id, "error", "config", message)
            integration.status = IntegrationStatus.ERROR
            integration.status_detail = message
            integration.last_error = message
            integration.last_error_at = datetime.now(UTC)
            return None
        # Counters describe the current run.
        self.ingest.sources.pop(connector.source, None)
        task = asyncio.create_task(connector.run(), name=f"integration-{integration.id}")
        running = _Running(connector, task, fingerprint)
        self.running[integration.id] = running
        self._event(session, integration.id, "info", "started", "Started")
        logger.info("Started integration %s (%s)", integration.name, integration.kind.value)
        return running

    async def _stop(self, integration_id: uuid.UUID) -> None:
        running = self.running.pop(integration_id, None)
        if running is None:
            return
        running.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await running.task

    async def restart(self, integration_id: uuid.UUID) -> None:
        """Drop the running connector so the next sync starts it again straight away."""
        await self._stop(integration_id)

    async def stop_all(self) -> None:
        for integration_id in list(self.running):
            await self._stop(integration_id)

    # --- persistence ----------------------------------------------------------------------

    @staticmethod
    def _event(
        session: Any,
        integration_id: uuid.UUID,
        level: str,
        kind: str,
        message: str,
        detail: dict[str, Any] | None = None,
        at: datetime | None = None,
    ) -> None:
        event = IntegrationEvent(
            id=uuid.uuid4(),
            integration_id=integration_id,
            level=level,
            kind=kind,
            message=message[:1_000],
            detail=detail or {},
        )
        if at is not None:
            event.at = at
        session.add(event)

    def counters(self, connector: Connector) -> dict[str, Any]:
        out: dict[str, Any] = dict(connector.counters)
        stats = self.ingest.sources.get(source_name(connector.ctx.integration_id))
        if stats is not None:
            out["ingest"] = stats.as_dict()
        return out

    def _persist(self, session: Any, integration: Integration, connector: Connector) -> None:
        status, detail = connector.status()
        integration.status = status
        integration.status_detail = detail
        integration.last_attempt_at = connector.last_attempt_at
        if connector.last_success_at is not None:
            integration.last_success_at = connector.last_success_at
        if connector.last_error_at is not None:
            integration.last_error_at = connector.last_error_at
            integration.last_error = connector.last_error
        integration.counters = self.counters(connector)
        while connector.events:
            e = connector.events.popleft()
            self._event(session, integration.id, e.level, e.kind, e.message, e.detail, e.at)
