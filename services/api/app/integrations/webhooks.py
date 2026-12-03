"""Webhook delivery (milestone 11).

Events
    ``alert.critical``           an alert that is (or became) critical and is not resolved
    ``incident.created``         a new incident
    ``work_order.updated``       a work order was created or changed (one per change)
    ``machine.status_changed``   a machine's operating state changed (latest state per scan)
    ``webhook.test``             sent by the "send test" action only

How it works
    1. *Scan*: every ``WEBHOOK_INTERVAL_S`` each enabled endpoint's subscribed events newer
       than its cursor (minus a small overlap for late commits) are written to the
       ``webhook_deliveries`` outbox. ``(endpoint, event_key)`` is unique, so an event is
       queued at most once per endpoint however often it is scanned, and across processes.
    2. *Send*: due deliveries are claimed with ``FOR UPDATE SKIP LOCKED`` and POSTed as JSON.
       A 2xx answer delivers; anything else is retried after 30 s, 2 min, 10 min, 30 min and
       2 h, then marked failed (retry by hand from the UI or API). An endpoint is switched off
       after ``WEBHOOK_DISABLE_AFTER_FAILURES`` consecutive failures.

Signing
    ``X-ITW-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>``.
    Receivers recompute it with their secret, compare in constant time, and reject old
    timestamps. ``X-ITW-Delivery`` is stable across retries, so receivers can de-duplicate.

Targets must be ``https`` URLs resolving to public addresses (``WEBHOOK_ALLOW_HTTP`` and
``WEBHOOK_ALLOW_PRIVATE_TARGETS`` relax this for local testing). Redirects are not followed.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.workers import beat
from app.db.session import get_sessionmaker
from app.integrations.secrets import webhook_secret, webhooks_available
from app.models import (
    Alert,
    AlertSeverity,
    AlertStatus,
    ApiRequest,
    Asset,
    Incident,
    IntegrationEvent,
    MachineStateRecord,
    Site,
    WebhookDelivery,
    WebhookDeliveryStatus,
    WebhookEndpoint,
    WorkOrder,
)

logger = logging.getLogger(__name__)

EVENT_TYPES: dict[str, str] = {
    "alert.critical": "A critical alert is raised (or an alert becomes critical)",
    "incident.created": "An incident is opened",
    "work_order.updated": "A work order is created or changes",
    "machine.status_changed": "A machine's operating state changes",
}
TEST_EVENT = "webhook.test"
RETRY_DELAYS_S = (30, 120, 600, 1_800, 7_200)
SCAN_OVERLAP = timedelta(minutes=2)
CLAIM_LEASE = timedelta(seconds=60)
SCAN_LIMIT = 500
SEND_BATCH = 20
USER_AGENT = "IndustrialTwinAI-Webhooks/1"


class TargetError(ValueError):
    """The URL may not be used as a webhook target."""


# --- target validation (SSRF guard) -------------------------------------------------------


def _address_allowed(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_url_syntax(url: str) -> tuple[str, int]:
    settings = get_settings()
    parts = urlsplit(url)
    allowed = {"https", "http"} if settings.webhook_allow_http else {"https"}
    if parts.scheme not in allowed:
        raise TargetError("URL must use https")
    if not parts.hostname:
        raise TargetError("URL needs a host name")
    if parts.username or parts.password:
        raise TargetError("URL must not contain credentials")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise TargetError("URL has an invalid port") from None
    return parts.hostname, port


async def resolve_public(host: str, port: int) -> str:
    """One address of ``host`` after checking that every address it resolves to is public.

    Callers connect to the returned address, not the name, so a second DNS lookup cannot
    swap in a private address after the check (DNS rebinding)."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise TargetError(f"cannot resolve {host}") from None
    addresses = [str(info[4][0]) for info in infos]
    if not addresses or not all(_address_allowed(a) for a in addresses):
        raise TargetError(f"{host} resolves to a private or reserved address")
    return addresses[0]


async def check_target(url: str) -> str | None:
    """Refuse URLs that resolve to private, loopback or link-local addresses.

    Returns the vetted address to connect to (None when private targets are allowed)."""
    host, port = check_url_syntax(url)
    if get_settings().webhook_allow_private_targets:
        return None
    return await resolve_public(host, port)


# --- signing ------------------------------------------------------------------------------


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={mac.hexdigest()}"


def verify_signature(secret: str, header: str, body: bytes, *, tolerance_s: int = 300) -> bool:
    """Receiver-side check (also used by the tests and documented for integrators)."""
    try:
        fields = dict(part.split("=", 1) for part in header.split(","))
        timestamp = int(fields["t"])
    except (KeyError, ValueError):
        return False
    if abs(time.time() - timestamp) > tolerance_s:
        return False
    expected = sign(secret, timestamp, body).split("v1=", 1)[1]
    return hmac.compare_digest(expected, fields.get("v1", ""))


# --- payloads -----------------------------------------------------------------------------


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _machine(asset: Asset, site: Site) -> dict[str, Any]:
    return {
        "machine_id": str(asset.id),
        "machine_tag": asset.tag,
        "machine_name": asset.name,
        "site_id": str(site.id),
        "site_code": site.code,
    }


def alert_payload(alert: Alert, asset: Asset, site: Site) -> dict[str, Any]:
    return {
        "alert_id": str(alert.id),
        **_machine(asset, site),
        "rule": alert.rule.value,
        "severity": alert.severity.value,
        "status": alert.status.value,
        "title": alert.title,
        "recommended_action": alert.recommended_action,
        "simulated": alert.simulated,
        "first_seen_at": _iso(alert.first_seen_at),
        "last_seen_at": _iso(alert.last_seen_at),
    }


def incident_payload(incident: Incident, asset: Asset, site: Site) -> dict[str, Any]:
    return {
        "incident_id": str(incident.id),
        "number": incident.number,
        **_machine(asset, site),
        "title": incident.title,
        "severity": incident.severity.value,
        "status": incident.status.value,
        "opened_at": _iso(incident.opened_at),
    }


def work_order_payload(order: WorkOrder, asset: Asset, site: Site) -> dict[str, Any]:
    return {
        "work_order_id": str(order.id),
        "number": order.number,
        **_machine(asset, site),
        "title": order.title,
        "status": order.status.value,
        "priority": order.priority.value,
        "source": order.source,
        "due_at": _iso(order.due_at),
        "completed_at": _iso(order.completed_at),
        "updated_at": _iso(order.updated_at),
    }


def state_payload(state: MachineStateRecord, asset: Asset, site: Site) -> dict[str, Any]:
    return {
        **_machine(asset, site),
        "state": state.state.value,
        "reasons": list(state.reasons),
        "since": _iso(state.state_since),
        "last_reading_at": _iso(state.last_reading_at),
    }


# --- scan ---------------------------------------------------------------------------------


def _site_condition(endpoint: WebhookEndpoint) -> Any:
    cond = Site.organization_id == endpoint.organization_id
    if endpoint.site_ids is not None:
        cond = and_(cond, Site.id.in_([uuid.UUID(s) for s in endpoint.site_ids]))
    return cond


async def collect_events(
    session: AsyncSession, endpoint: WebhookEndpoint, since: datetime
) -> list[tuple[str, str, dict[str, Any]]]:
    """(event_key, event_type, payload) for every subscribed event after ``since``."""
    events: list[tuple[str, str, dict[str, Any]]] = []
    where_site = _site_condition(endpoint)
    wanted = set(endpoint.events)
    created = endpoint.created_at

    if "alert.critical" in wanted:
        rows = await session.execute(
            select(Alert, Asset, Site)
            .join(Asset, Asset.id == Alert.asset_id)
            .join(Site, Site.id == Asset.site_id)
            .where(
                where_site,
                Alert.severity == AlertSeverity.CRITICAL,
                Alert.status != AlertStatus.RESOLVED,
                Alert.last_seen_at >= since,
            )
            .order_by(Alert.last_seen_at)
            .limit(SCAN_LIMIT)
        )
        events += [
            (f"alert.critical:{a.id}", "alert.critical", alert_payload(a, asset, site))
            for a, asset, site in rows
        ]
    if "incident.created" in wanted:
        rows2 = await session.execute(
            select(Incident, Asset, Site)
            .join(Asset, Asset.id == Incident.asset_id)
            .join(Site, Site.id == Asset.site_id)
            .where(where_site, Incident.created_at >= max(since, created))
            .order_by(Incident.created_at)
            .limit(SCAN_LIMIT)
        )
        events += [
            (f"incident.created:{i.id}", "incident.created", incident_payload(i, asset, site))
            for i, asset, site in rows2
        ]
    if "work_order.updated" in wanted:
        rows3 = await session.execute(
            select(WorkOrder, Asset, Site)
            .join(Asset, Asset.id == WorkOrder.asset_id)
            .join(Site, Site.id == Asset.site_id)
            .where(where_site, WorkOrder.updated_at >= max(since, created))
            .order_by(WorkOrder.updated_at)
            .limit(SCAN_LIMIT)
        )
        events += [
            (
                f"work_order.updated:{w.id}:{w.updated_at.isoformat()}",
                "work_order.updated",
                work_order_payload(w, asset, site),
            )
            for w, asset, site in rows3
        ]
    if "machine.status_changed" in wanted:
        rows4 = await session.execute(
            select(MachineStateRecord, Asset, Site)
            .join(Asset, Asset.id == MachineStateRecord.asset_id)
            .join(Site, Site.id == Asset.site_id)
            .where(where_site, MachineStateRecord.state_since >= max(since, created))
            .order_by(MachineStateRecord.state_since)
            .limit(SCAN_LIMIT)
        )
        events += [
            (
                f"machine.status_changed:{st.asset_id}:{st.state_since.isoformat()}",
                "machine.status_changed",
                state_payload(st, asset, site),
            )
            for st, asset, site in rows4
        ]
    return events


async def enqueue(
    session: AsyncSession,
    endpoint_id: uuid.UUID,
    events: list[tuple[str, str, dict[str, Any]]],
    *,
    is_test: bool = False,
) -> int:
    if not events:
        return 0
    now = datetime.now(UTC)
    stmt = (
        pg_insert(WebhookDelivery)
        .values(
            [
                {
                    "id": uuid.uuid4(),
                    "endpoint_id": endpoint_id,
                    "event_key": key[:200],
                    "event_type": kind,
                    "payload": payload,
                    "status": WebhookDeliveryStatus.PENDING,
                    "next_attempt_at": now,
                    "is_test": is_test,
                }
                for key, kind, payload in events
            ]
        )
        .on_conflict_do_nothing(constraint="uq_webhook_deliveries_event")
        .returning(WebhookDelivery.id)
    )
    return len((await session.execute(stmt)).all())


async def scan(session: AsyncSession) -> int:
    """Queue new events for every enabled endpoint; returns how many were queued."""
    now = datetime.now(UTC)
    endpoints = (
        await session.scalars(
            select(WebhookEndpoint)
            .where(WebhookEndpoint.enabled.is_(True))
            .with_for_update(skip_locked=True)
        )
    ).all()
    queued = 0
    for endpoint in endpoints:
        events = await collect_events(session, endpoint, endpoint.cursor_at - SCAN_OVERLAP)
        queued += await enqueue(session, endpoint.id, events)
        endpoint.cursor_at = now
    await session.commit()
    return queued


# --- send ---------------------------------------------------------------------------------


@dataclass
class SendResult:
    ok: bool
    status_code: int | None
    error: str | None
    duration_ms: int


def envelope(delivery: WebhookDelivery, endpoint: WebhookEndpoint) -> bytes:
    body = {
        "id": str(delivery.id),
        "type": delivery.event_type,
        "created_at": _iso(delivery.created_at) or datetime.now(UTC).isoformat(),
        "organization_id": str(endpoint.organization_id),
        "test": delivery.is_test,
        "data": delivery.payload,
    }
    return json.dumps(body, separators=(",", ":"), sort_keys=True).encode()


async def post(
    endpoint: WebhookEndpoint,
    delivery: WebhookDelivery,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SendResult:
    started = time.monotonic()

    def done(ok: bool, code: int | None, error: str | None) -> SendResult:
        return SendResult(ok, code, error, int((time.monotonic() - started) * 1000))

    try:
        pinned = await check_target(endpoint.url)
        secret = webhook_secret(endpoint.id, endpoint.secret_version)
    except Exception as exc:
        return done(False, None, str(exc)[:300])
    body = envelope(delivery, endpoint)
    timestamp = int(time.time())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "X-ITW-Event": delivery.event_type,
        "X-ITW-Delivery": str(delivery.id),
        "X-ITW-Timestamp": str(timestamp),
        "X-ITW-Signature": sign(secret, timestamp, body),
    }
    try:
        async with httpx.AsyncClient(
            timeout=get_settings().webhook_timeout_s,
            follow_redirects=False,
            transport=transport,
        ) as client:
            url = httpx.URL(endpoint.url)
            extensions: dict[str, Any] = {}
            if pinned is not None:
                # Connect to the address that was checked; keep the name for the Host
                # header and for TLS (SNI and certificate verification).
                headers["Host"] = url.netloc.decode("ascii")
                extensions["sni_hostname"] = url.host
                url = url.copy_with(host=pinned)
            response = await client.post(url, content=body, headers=headers, extensions=extensions)
    except httpx.TimeoutException:
        return done(False, None, "timed out")
    except httpx.HTTPError as exc:
        return done(False, None, f"connection failed ({type(exc).__name__})")
    if 200 <= response.status_code < 300:
        return done(True, response.status_code, None)
    return done(False, response.status_code, f"HTTP {response.status_code}")


def apply_result(
    endpoint: WebhookEndpoint, delivery: WebhookDelivery, result: SendResult, now: datetime
) -> None:
    settings = get_settings()
    delivery.last_attempt_at = now
    delivery.last_status_code = result.status_code
    delivery.last_error = result.error
    if result.ok:
        delivery.status = WebhookDeliveryStatus.DELIVERED
        delivery.delivered_at = now
        delivery.next_attempt_at = None
        endpoint.consecutive_failures = 0
        endpoint.last_success_at = now
        return
    endpoint.consecutive_failures += 1
    endpoint.last_failure_at = now
    if delivery.is_test or delivery.attempts >= settings.webhook_max_attempts:
        delivery.status = WebhookDeliveryStatus.FAILED
        delivery.next_attempt_at = None
    else:
        delay = RETRY_DELAYS_S[min(delivery.attempts - 1, len(RETRY_DELAYS_S) - 1)]
        delivery.status = WebhookDeliveryStatus.PENDING
        delivery.next_attempt_at = now + timedelta(seconds=delay)
    if (
        endpoint.enabled
        and endpoint.consecutive_failures >= settings.webhook_disable_after_failures
    ):
        endpoint.enabled = False
        endpoint.disabled_reason = (
            f"Switched off after {endpoint.consecutive_failures} consecutive failed deliveries"
        )
        logger.warning("Webhook endpoint %s switched off after repeated failures", endpoint.id)


async def send_due(
    transport: httpx.AsyncBaseTransport | None = None, *, limit: int = SEND_BATCH
) -> int:
    """Claim and send due deliveries; returns how many were attempted."""
    now = datetime.now(UTC)
    async with get_sessionmaker()() as session:
        rows = (
            (
                await session.execute(
                    select(WebhookDelivery)
                    .join(WebhookEndpoint, WebhookEndpoint.id == WebhookDelivery.endpoint_id)
                    .where(
                        WebhookDelivery.status == WebhookDeliveryStatus.PENDING,
                        WebhookDelivery.next_attempt_at <= now,
                        WebhookEndpoint.enabled.is_(True),
                    )
                    .order_by(WebhookDelivery.next_attempt_at)
                    .limit(limit)
                    .with_for_update(of=WebhookDelivery, skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        claimed = [d.id for d in rows]
        for d in rows:  # lease: another process will not pick these up while we send
            d.attempts += 1
            d.next_attempt_at = now + CLAIM_LEASE
        await session.commit()
    if not claimed:
        return 0
    await asyncio.gather(*(deliver(did, transport=transport) for did in claimed))
    return len(claimed)


async def deliver(
    delivery_id: uuid.UUID, *, transport: httpx.AsyncBaseTransport | None = None
) -> WebhookDelivery | None:
    """Send one claimed delivery and record the outcome."""
    async with get_sessionmaker()() as session:
        delivery = await session.get(WebhookDelivery, delivery_id)
        if delivery is None:
            return None
        endpoint = await session.get(WebhookEndpoint, delivery.endpoint_id)
        if endpoint is None:
            return None
        result = await post(endpoint, delivery, transport=transport)
        # Lock the endpoint row only for the bookkeeping, not while waiting on the network.
        await session.refresh(endpoint, with_for_update=True)
        apply_result(endpoint, delivery, result, datetime.now(UTC))
        await session.commit()
        if not result.ok:
            logger.info(
                "Webhook delivery %s to endpoint %s failed (attempt %d): %s",
                delivery.id,
                endpoint.id,
                delivery.attempts,
                result.error,
            )
        return delivery


async def send_test(
    endpoint_id: uuid.UUID, *, transport: httpx.AsyncBaseTransport | None = None
) -> WebhookDelivery | None:
    """Queue and send a ``webhook.test`` event right away (one attempt, logged)."""
    async with get_sessionmaker()() as session:
        delivery = WebhookDelivery(
            id=uuid.uuid4(),
            endpoint_id=endpoint_id,
            event_key=f"{TEST_EVENT}:{uuid.uuid4()}",
            event_type=TEST_EVENT,
            payload={"message": "Test event from IndustrialTwin AI"},
            status=WebhookDeliveryStatus.PENDING,
            attempts=1,
            next_attempt_at=datetime.now(UTC) + CLAIM_LEASE,
            is_test=True,
        )
        session.add(delivery)
        await session.commit()
    return await deliver(delivery.id, transport=transport)


async def prune(session: AsyncSession, *, request_retention_days: int) -> None:
    now = datetime.now(UTC)
    await session.execute(
        delete(ApiRequest).where(ApiRequest.at < now - timedelta(days=request_retention_days))
    )
    # Connector events (status changes, errors) are history for troubleshooting: 30 days.
    await session.execute(
        delete(IntegrationEvent).where(IntegrationEvent.at < now - timedelta(days=30))
    )
    await session.execute(
        delete(WebhookDelivery).where(
            WebhookDelivery.status != WebhookDeliveryStatus.PENDING,
            or_(
                WebhookDelivery.delivered_at < now - timedelta(days=30),
                and_(
                    WebhookDelivery.delivered_at.is_(None),
                    WebhookDelivery.created_at < now - timedelta(days=30),
                ),
            ),
        )
    )
    await session.commit()


async def retry_failed(
    session: AsyncSession, endpoint_id: uuid.UUID, delivery_id: uuid.UUID | None
) -> int:
    """Put failed deliveries (one, or all of an endpoint) back in the queue."""
    stmt = update(WebhookDelivery).where(
        WebhookDelivery.endpoint_id == endpoint_id,
        WebhookDelivery.status == WebhookDeliveryStatus.FAILED,
        WebhookDelivery.is_test.is_(False),
    )
    if delivery_id is not None:
        stmt = stmt.where(WebhookDelivery.id == delivery_id)
    result = await session.execute(
        stmt.values(
            status=WebhookDeliveryStatus.PENDING,
            attempts=0,
            next_attempt_at=datetime.now(UTC),
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)


class WebhookJob:
    """Scans for events and sends due deliveries in the background."""

    def __init__(
        self,
        interval_s: float,
        *,
        request_retention_days: int = 30,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.interval_s = interval_s
        self.request_retention_days = request_retention_days
        self.transport = transport
        self.last_run_at: datetime | None = None
        self.last_error: str | None = None
        self._last_prune = float("-inf")  # prune on the first pass

    async def run_once(self) -> None:
        async with get_sessionmaker()() as session:
            await scan(session)
        while await send_due(self.transport) == SEND_BATCH:
            pass
        await self.maybe_prune()
        self.last_run_at = datetime.now(UTC)

    async def maybe_prune(self) -> None:
        """Hourly retention clean-up. Runs whether or not webhooks can be sent: the API
        request log and connector events need pruning either way."""
        if time.monotonic() - self._last_prune > 3_600:
            async with get_sessionmaker()() as session:
                await prune(session, request_retention_days=self.request_retention_days)
            self._last_prune = time.monotonic()

    async def run_forever(self) -> None:
        if not webhooks_available():
            logger.warning("Webhooks are off: INTEGRATIONS_SECRET_KEY is not configured")
        while True:
            try:
                if webhooks_available():
                    await self.run_once()
                else:
                    await self.maybe_prune()
                self.last_error = None
                beat("webhooks")
            except Exception as exc:
                self.last_error = type(exc).__name__
                logger.exception("Webhook job failed")
            await asyncio.sleep(self.interval_s)
