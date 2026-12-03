"""Connectors: long-running sources of machine readings.

Every connector maps what it receives to a ``TelemetryMessage`` and calls
``IngestService.submit`` with its organization and site, so readings go through the same
validation, de-duplication (one reading per machine and timestamp), state evaluation,
alerting and analytics as the built-in MQTT path. A connector can only feed machines of
its own site.

``Connector.run`` retries a failed session with exponential backoff and jitter; status,
errors and counters are kept in memory and written to the database by the manager.
"""

import asyncio
import contextlib
import logging
import random
import time
import uuid
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from asyncua.client.client import Client as OpcuaClient
from industrialtwin_common.messages import Metrics, SimulationTruth, TelemetryMessage
from industrialtwin_common.mqtt import MqttService, MqttSettings

from app.core.config import get_settings
from app.integrations.config import (
    MappingError,
    MqttConfig,
    OpcuaConfig,
    OpcuaMachine,
    SimulatedConfig,
    build_message,
    map_mqtt_payload,
    message_id_for,
    parse_number,
)
from app.integrations.secrets import (
    SecretUnavailableError,
    ca_file_path,
    read_secret,
    redact,
)
from app.integrations.webhooks import TargetError, resolve_public
from app.models import IntegrationKind, IntegrationStatus
from app.telemetry.ingest import IngestService, SubmitOutcome
from app.telemetry.registry import MachineInfo, MachineRegistry

logger = logging.getLogger(__name__)

# An error newer than the last success marks a working connector "degraded" for this long.
DEGRADED_WINDOW = timedelta(minutes=5)
_EVENT_EVERY_S = 60.0  # repeated identical problems are logged as events at most this often


@dataclass
class ConnectorContext:
    integration_id: uuid.UUID
    name: str
    kind: IntegrationKind
    organization_id: uuid.UUID
    # Bounds which ITW_SECRET_ variables this integration may read (see secrets.py).
    organization_slug: str
    site_id: uuid.UUID
    site_code: str
    secret_env: str | None
    config: Any
    ingest: IngestService
    registry: MachineRegistry
    # Tests substitute a mock transport for HTTP providers; None uses the network.
    http_transport: httpx.AsyncBaseTransport | None = None


@dataclass
class EventRecord:
    level: str
    kind: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)
    at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class ProbeResult:
    ok: bool
    message: str
    detail: dict[str, Any] = field(default_factory=dict)


def source_name(integration_id: uuid.UUID) -> str:
    return f"integration:{integration_id}"


class Connector(ABC):
    min_backoff_s = 2.0
    max_backoff_s = 60.0

    def __init__(self, ctx: ConnectorContext) -> None:
        self.ctx = ctx
        self.connected = False
        self.last_attempt_at: datetime | None = None
        self.last_success_at: datetime | None = None
        self.last_error: str | None = None
        self.last_error_at: datetime | None = None
        self.counters: dict[str, int] = {}
        self.events: deque[EventRecord] = deque(maxlen=100)
        self._event_times: dict[str, float] = {}

    @property
    def source(self) -> str:
        return source_name(self.ctx.integration_id)

    # --- status and events ----------------------------------------------------------------

    def count(self, name: str, n: int = 1) -> None:
        self.counters[name] = self.counters.get(name, 0) + n

    def log(self, level: str, kind: str, message: str, **detail: Any) -> None:
        """Record an event (deduplicated per kind+message for a minute) and log it."""
        key = f"{kind}:{message}"
        now = time.monotonic()
        if now - self._event_times.get(key, float("-inf")) < _EVENT_EVERY_S:
            return
        self._event_times[key] = now
        self.events.append(EventRecord(level, kind, message, detail))
        log_level = {"error": logging.ERROR, "warning": logging.WARNING}.get(level, logging.INFO)
        logger.log(
            log_level,
            "integration %s (%s): %s",
            self.ctx.name,
            self.ctx.kind.value,
            message,
            extra={"integration_id": str(self.ctx.integration_id), "event": kind},
        )

    def safe(self, exc: BaseException | str) -> str:
        text = exc if isinstance(exc, str) else (str(exc) or type(exc).__name__)
        return redact(text, self._secret_value())[:300]

    def _secret_value(self) -> str | None:
        try:
            return read_secret(self.ctx.secret_env, self.ctx.organization_slug)
        except SecretUnavailableError:
            return None

    def note_error(self, message: str, kind: str = "error", level: str = "error") -> None:
        self.last_error = message
        self.last_error_at = datetime.now(UTC)
        self.count("errors")
        self.log(level, kind, message)

    def note_success(self) -> None:
        self.last_success_at = datetime.now(UTC)

    def set_connected(self, connected: bool, detail: str | None = None) -> None:
        if connected == self.connected:
            return
        self.connected = connected
        if connected:
            self.count("connects")
            self.log("info", "connected", detail or "Connected")
        else:
            self.count("disconnects")
            self.log("warning", "disconnected", detail or "Disconnected")

    def status(self) -> tuple[IntegrationStatus, str | None]:
        now = datetime.now(UTC)
        if self.connected:
            recent_error = (
                self.last_error_at is not None
                and now - self.last_error_at < DEGRADED_WINDOW
                and (self.last_success_at is None or self.last_error_at > self.last_success_at)
            )
            if recent_error:
                return IntegrationStatus.DEGRADED, self.last_error
            return IntegrationStatus.CONNECTED, None
        if self.last_error:
            return IntegrationStatus.ERROR, self.last_error
        return IntegrationStatus.CONNECTING, None

    # --- readings -------------------------------------------------------------------------

    async def emit(self, message: TelemetryMessage) -> SubmitOutcome:
        outcome = await self.ctx.ingest.submit(
            message,
            source=self.source,
            organization_id=self.ctx.organization_id,
            site_id=self.ctx.site_id,
        )
        if outcome == "queued":
            self.note_success()
        elif outcome == "unknown":
            self.note_error(
                f"Machine {message.machine_id} is not registered at site {self.ctx.site_code}",
                kind="unknown_machine",
                level="warning",
            )
        elif outcome == "queue_full":
            self.note_error("Ingest queue is full; readings were dropped", kind="dropped")
        return outcome

    def reject(self, label: str, error: MappingError) -> None:
        self.count("mapping_errors")
        self.ctx.ingest.reject_invalid(self.source, label, error)
        self.note_error(f"Rejected data from {label}: {error}", kind="invalid", level="warning")

    # --- lifecycle ------------------------------------------------------------------------

    def target(self) -> tuple[str, int] | None:
        """Host and port this connector opens a network connection to (None: no socket)."""
        return None

    async def vet_target(self) -> None:
        """Refuse private, loopback and link-local targets unless they are allowed
        (CONNECTOR_ALLOW_PRIVATE_TARGETS), so a tenant cannot use a connector to probe the
        deployment's internal network. Checked before every connection attempt."""
        target = self.target()
        if target is None or get_settings().connector_private_targets_allowed:
            return
        await resolve_public(*target)

    async def run(self) -> None:
        """Run sessions forever; back off and retry after each failure."""
        backoff = self.min_backoff_s
        while True:
            self.last_attempt_at = datetime.now(UTC)
            started = time.monotonic()
            try:
                await self.vet_target()
                await self.session()
                raise ConnectionError("session ended")
            except asyncio.CancelledError:
                raise
            except (SecretUnavailableError, TargetError) as exc:
                self.set_connected(False)
                self.note_error(str(exc), kind="config")
                backoff = self.max_backoff_s  # nothing changes until someone fixes the config
            except Exception as exc:
                self.set_connected(False)
                self.note_error(f"{type(exc).__name__}: {self.safe(exc)}", kind="connection")
                if time.monotonic() - started > 2 * self.max_backoff_s:
                    backoff = self.min_backoff_s  # it had been working: retry quickly
            self.count("retries")
            await asyncio.sleep(backoff * random.uniform(0.8, 1.2))  # noqa: S311 - not crypto
            backoff = min(backoff * 2, self.max_backoff_s)

    @abstractmethod
    async def session(self) -> None:
        """Connect and process until something fails (raise to trigger a retry)."""

    @abstractmethod
    async def test(self) -> ProbeResult:
        """A one-off connection check that stores nothing."""


# --- external MQTT broker -------------------------------------------------------------------


class MqttConnector(Connector):
    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self.cfg: MqttConfig = ctx.config
        self._last_ts: dict[str, datetime] = {}
        self.service: MqttService | None = None

    def _settings(self, *, client_id: str, clean_session: bool) -> MqttSettings:
        password = None
        if self.cfg.username:
            password = read_secret(self.ctx.secret_env, self.ctx.organization_slug)
            if self.ctx.secret_env and password is None:
                raise SecretUnavailableError(f"{self.ctx.secret_env} is not set")
        return MqttSettings(
            host=self.cfg.host,
            port=self.cfg.port,
            client_id=client_id,
            username=self.cfg.username,
            password=password,
            clean_session=clean_session,
            tls=self.cfg.tls,
            tls_ca_file=ca_file_path(self.cfg.tls_ca_file),
            min_backoff_s=self.min_backoff_s,
            max_backoff_s=self.max_backoff_s,
        )

    @property
    def client_id(self) -> str:
        return self.cfg.client_id or f"itw-int-{self.ctx.integration_id.hex[:16]}"

    def target(self) -> tuple[str, int] | None:
        return self.cfg.host, self.cfg.port

    async def session(self) -> None:
        # A persistent session (QoS 1) lets the broker queue readings while we reconnect;
        # redeliveries are de-duplicated by ingest.
        service = MqttService(
            self._settings(client_id=self.client_id, clean_session=self.cfg.qos == 0),
            subscriptions=[(t, self.cfg.qos) for t in self.cfg.topics],
            on_message=self._on_message,
        )
        self.service = service
        monitor = asyncio.create_task(self._monitor(service))
        try:
            await service.run()  # reconnects by itself; only returns by raising
        finally:
            monitor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await monitor
            self.service = None

    async def _monitor(self, service: MqttService) -> None:
        last_error: str | None = None
        while True:
            where = f"{self.cfg.host}:{self.cfg.port}"
            self.set_connected(service.connected, f"Connected to {where}")
            if service.last_error and service.last_error != last_error:
                self.note_error(
                    f"Broker {where}: {self.safe(service.last_error)}", kind="connection"
                )
            last_error = service.last_error
            await asyncio.sleep(0.5)

    async def _on_message(self, topic: str, payload: bytes) -> None:
        self.count("messages")
        try:
            message = map_mqtt_payload(
                self.cfg,
                topic,
                payload,
                integration_id=self.ctx.integration_id,
                site_code=self.ctx.site_code,
                received_at=datetime.now(UTC),
            )
        except MappingError as exc:
            self.reject(topic, exc)
            return
        tag, ts = message.machine_id, message.timestamp
        last = self._last_ts.get(tag)
        if last is not None and 0 <= (ts - last).total_seconds() < self.cfg.min_interval_s:
            self.count("skipped_sampling")
            return
        if await self.emit(message) == "queued":
            self._last_ts[tag] = ts

    async def test(self) -> ProbeResult:
        settings = self._settings(
            client_id=f"{self.client_id}-test-{uuid.uuid4().hex[:6]}", clean_session=True
        )
        service = MqttService(settings)
        task = asyncio.create_task(service.run())
        try:
            ok = await service.wait_connected(10.0)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        where = f"{self.cfg.host}:{self.cfg.port}"
        if ok:
            return ProbeResult(True, f"Connected to {where}", {"tls": self.cfg.tls})
        reason = self.safe(service.last_error) if service.last_error else "no answer in 10 s"
        return ProbeResult(False, f"Could not connect to {where}: {reason}")


# --- OPC UA -------------------------------------------------------------------------------


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class OpcuaConnector(Connector):
    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self.cfg: OpcuaConfig = ctx.config

    def target(self) -> tuple[str, int] | None:
        parts = urlsplit(self.cfg.endpoint)
        return parts.hostname or "", parts.port or 4840

    def _client(self) -> OpcuaClient:
        client = OpcuaClient(url=self.cfg.endpoint, timeout=self.cfg.timeout_s)
        if self.cfg.username:
            password = read_secret(self.ctx.secret_env, self.ctx.organization_slug)
            if password is None:
                raise SecretUnavailableError(
                    f"{self.ctx.secret_env or 'secret_env'} must hold the OPC UA password"
                )
            client.set_user(self.cfg.username)
            client.set_password(password)
        return client

    async def session(self) -> None:
        client = self._client()
        async with client:
            self.set_connected(True, f"Connected to {self.cfg.endpoint}")
            while True:
                started = time.monotonic()
                for machine in self.cfg.machines:
                    await self._poll(client, machine)
                self.count("polls")
                elapsed = time.monotonic() - started
                await asyncio.sleep(max(0.0, self.cfg.sampling_interval_s - elapsed))

    async def _read(
        self, client: OpcuaClient, machine: OpcuaMachine
    ) -> tuple[dict[str, float | None], list[datetime], list[str]]:
        names = list(machine.nodes)
        nodes = [client.get_node(machine.nodes[n]) for n in names]
        values = await client.read_attributes(nodes)
        metrics: dict[str, float | None] = {}
        stamps: list[datetime] = []
        bad: list[str] = []
        for name, dv in zip(names, values, strict=True):
            code = dv.StatusCode
            if code is not None and not code.is_good():
                metrics[name] = None
                bad.append(f"{name}: {code.name}")
                continue
            try:
                metrics[name] = parse_number(dv.Value.Value if dv.Value else None, name)
            except MappingError as exc:
                metrics[name] = None
                bad.append(str(exc))
                continue
            stamp = _utc(dv.SourceTimestamp) or _utc(dv.ServerTimestamp)
            if stamp is not None:
                stamps.append(stamp)
        return metrics, stamps, bad

    async def _poll(self, client: OpcuaClient, machine: OpcuaMachine) -> None:
        metrics, stamps, bad = await self._read(client, machine)
        label = f"{self.cfg.endpoint} {machine.tag}"
        if bad:
            self.count("bad_values", len(bad))
            self.note_error(f"{label}: {'; '.join(bad[:3])}", kind="invalid", level="warning")
        # The server's timestamps, so an unchanged value is recognised as a duplicate.
        ts = max(stamps) if stamps else datetime.now(UTC)
        try:
            message = build_message(
                integration_id=self.ctx.integration_id,
                site_code=self.ctx.site_code,
                tag=machine.tag,
                timestamp=ts,
                metrics=metrics,
            )
        except MappingError as exc:
            self.reject(label, exc)
            return
        await self.emit(message)

    async def test(self) -> ProbeResult:
        try:
            client = self._client()
        except SecretUnavailableError as exc:
            return ProbeResult(False, str(exc))
        try:
            async with asyncio.timeout(self.cfg.timeout_s * 2):
                async with client:
                    results: dict[str, Any] = {}
                    problems: list[str] = []
                    for machine in self.cfg.machines:
                        metrics, _, bad = await self._read(client, machine)
                        results[machine.tag] = metrics
                        problems.extend(f"{machine.tag} {b}" for b in bad)
        except Exception as exc:
            msg = f"Could not read from {self.cfg.endpoint}: {type(exc).__name__}: {self.safe(exc)}"
            return ProbeResult(False, msg)
        if problems:
            return ProbeResult(
                False, f"Connected, but {len(problems)} node(s) failed", {"problems": problems}
            )
        nodes = sum(len(m.nodes) for m in self.cfg.machines)
        return ProbeResult(True, f"Connected and read {nodes} node(s)", {"values": results})


# --- simulated ------------------------------------------------------------------------------

# Typical values used when a machine has no limits for a metric.
_NOMINAL = {
    "temperature_c": 55.0,
    "vibration_mm_s": 2.5,
    "pressure_bar": 6.0,
    "current_a": 40.0,
    "power_kw": 22.0,
    "rpm": 1_480.0,
    "utilization_pct": 75.0,
}
_NOISE = 0.02  # relative standard deviation


class SimulatedConnector(Connector):
    """Generates plausible readings for the site's registered machines. Every reading
    carries simulation ground truth (``sim``), so it is stored as simulated data."""

    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self.cfg: SimulatedConfig = ctx.config
        self.rng = random.Random(self.cfg.seed)  # noqa: S311 - simulation, not crypto
        self._seq = 0

    def machines(self) -> list[MachineInfo]:
        wanted = set(self.cfg.tags)
        return [
            m
            for m in self.ctx.registry.all()
            if m.site_id == self.ctx.site_id and (not wanted or m.machine_id in wanted)
        ]

    def _value(self, machine: MachineInfo, metric: str) -> float:
        limit = machine.limits.get(metric)
        centre = _NOMINAL[metric]
        if limit is not None and limit.warn_low is not None and limit.warn_high is not None:
            centre = (limit.warn_low + limit.warn_high) / 2
        elif limit is not None and limit.warn_high is not None:
            centre = 0.7 * limit.warn_high
        value = self.rng.gauss(centre, abs(centre) * _NOISE)
        return round(max(value, 0.0) if metric != "temperature_c" else value, 3)

    def reading(self, machine: MachineInfo, ts: datetime) -> TelemetryMessage:
        self._seq += 1
        metrics = {m: self._value(machine, m) for m in _NOMINAL}
        metrics["utilization_pct"] = min(metrics["utilization_pct"], 100.0)
        return TelemetryMessage(
            message_id=message_id_for(self.ctx.integration_id, machine.machine_id, ts),
            factory_id=self.ctx.site_code,
            machine_id=machine.machine_id,
            timestamp=ts,
            seq=self._seq,
            metrics=Metrics(**metrics),
            sim=SimulationTruth(scenario=None, health=1.0),
        )

    async def session(self) -> None:
        self.set_connected(True, "Simulated source started")
        while True:
            machines = self.machines()
            if not machines:
                self.note_error(
                    f"No matching machines are registered at site {self.ctx.site_code}",
                    kind="config",
                    level="warning",
                )
            ts = datetime.now(UTC)
            for machine in machines:
                await self.emit(self.reading(machine, ts))
            self.count("ticks")
            await asyncio.sleep(self.cfg.interval_s)

    async def test(self) -> ProbeResult:
        machines = self.machines()
        if not machines:
            return ProbeResult(False, f"No matching machines at site {self.ctx.site_code}")
        tags = sorted(m.machine_id for m in machines)
        return ProbeResult(
            True,
            f"Would generate simulated readings for {len(tags)} machine(s)",
            {"machines": tags, "simulated": True},
        )
