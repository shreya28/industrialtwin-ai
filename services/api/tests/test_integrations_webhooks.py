"""Milestone 11 webhooks against a simulated receiver (an in-process mock HTTP transport):
event scanning, signatures, de-duplication, retries, failure handling, the test action and
secret rotation, and organization/site isolation."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.integrations import webhooks
from app.models import (
    Alert,
    AlertRule,
    AlertSeverity,
    AlertStatus,
    ApiRequest,
    IntegrationEvent,
    MachineState,
    MachineStateRecord,
    WebhookDelivery,
    WebhookDeliveryStatus,
    WebhookEndpoint,
)
from app.telemetry.runtime import TelemetryRuntime
from tests.conftest import create, make_asset, make_site

API = "/api/v1"
pytestmark = pytest.mark.simulated_external


class Receiver:
    """Records requests and answers with a configurable status."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json={"ok": self.status < 300})

    def events(self) -> list[str]:
        return [r.headers["x-itw-event"] for r in self.requests]


@pytest.fixture
def receiver(fresh_runtime: TelemetryRuntime) -> Receiver:
    rx = Receiver()
    assert fresh_runtime.webhooks is not None
    fresh_runtime.webhooks.transport = httpx.MockTransport(rx)
    return rx


async def setup(c: AsyncClient, code: str = "CHN-01") -> tuple[str, str]:
    site = await make_site(c, code=code, name=code)
    asset = await make_asset(c, site["id"], tag="PMP-1")
    return site["id"], asset["id"]


async def endpoint(c: AsyncClient, **overrides: Any) -> dict[str, Any]:
    body = {
        "name": "Ops",
        "url": "https://hooks.example.test/itw",
        "events": [
            "incident.created",
            "work_order.updated",
            "alert.critical",
            "machine.status_changed",
        ],
    }
    return await create(c, f"{API}/integrations/webhooks", **{**body, **overrides})


async def run(runtime: TelemetryRuntime) -> None:
    assert runtime.webhooks is not None
    await runtime.webhooks.run_once()


async def test_events_are_signed_delivered_once_and_carry_a_stable_id(
    db_client: AsyncClient, receiver: Receiver, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    _, asset_id = await setup(c)
    hook = await endpoint(c)
    secret = hook["secret"]
    assert secret.startswith("whsec_")
    listed = (await c.get(f"{API}/integrations/webhooks")).json()
    assert "secret" not in listed[0]

    incident = await create(c, f"{API}/incidents", asset_id=asset_id, title="Seal leak")
    order = await create(
        c,
        f"{API}/work-orders",
        asset_id=asset_id,
        title="Replace seal",
        issue="Leak",
        recommended_action="Replace",
    )
    now = datetime.now(UTC)
    async with get_sessionmaker()() as s:
        s.add(
            Alert(
                id=uuid.uuid4(),
                asset_id=uuid.UUID(asset_id),
                rule=AlertRule.THRESHOLD,
                dedup_key="threshold",
                severity=AlertSeverity.CRITICAL,
                peak_severity=AlertSeverity.CRITICAL,
                status=AlertStatus.ACTIVE,
                title="Temperature past alarm",
                description="x",
                recommended_action="Stop the pump",
                source_type="machine_state",
                evidence={},
                simulated=True,
                first_seen_at=now,
                last_seen_at=now,
                occurrences=1,
            )
        )
        s.add(
            MachineStateRecord(
                asset_id=uuid.UUID(asset_id),
                state=MachineState.CRITICAL,
                reasons=["temperature_c 99 ≥ alarm 95"],
                state_since=now,
                last_reading_at=now,
            )
        )
        await s.commit()

    await run(fresh_runtime)
    assert sorted(receiver.events()) == [
        "alert.critical",
        "incident.created",
        "machine.status_changed",
        "work_order.updated",
    ]
    for request in receiver.requests:
        body = request.content
        assert webhooks.verify_signature(secret, request.headers["x-itw-signature"], body)
        envelope = json.loads(body)
        assert envelope["id"] == request.headers["x-itw-delivery"]
        assert envelope["organization_id"] == hook_org(c)
    incident_body = next(
        json.loads(r.content)
        for r in receiver.requests
        if r.headers["x-itw-event"] == "incident.created"
    )
    assert incident_body["data"]["incident_id"] == incident["id"]
    assert incident_body["data"]["site_code"] == "CHN-01"

    # Scanning again (overlapping window) does not deliver anything twice.
    await run(fresh_runtime)
    assert len(receiver.requests) == 4
    # A change to the work order is a new event.
    resp = await c.patch(f"{API}/work-orders/{order['id']}", json={"title": "Replace both seals"})
    assert resp.status_code == 200, resp.text
    await run(fresh_runtime)
    assert receiver.events().count("work_order.updated") == 2

    deliveries = (await c.get(f"{API}/integrations/webhooks/{hook['id']}/deliveries")).json()
    assert len(deliveries) == 5 and {d["status"] for d in deliveries} == {"delivered"}


def hook_org(c: AsyncClient) -> str:
    org: str = c.user.organization_id  # type: ignore[attr-defined]
    return org


async def test_failed_deliveries_back_off_fail_and_can_be_retried(
    db_client: AsyncClient,
    receiver: Receiver,
    fresh_runtime: TelemetryRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c = db_client
    _, asset_id = await setup(c)
    hook = await endpoint(c, events=["incident.created"])
    await create(c, f"{API}/incidents", asset_id=asset_id, title="Leak")
    receiver.status = 503
    await run(fresh_runtime)
    async with get_sessionmaker()() as s:
        d = await s.scalar(select(WebhookDelivery))
        assert d is not None
        assert (d.status, d.attempts, d.last_status_code) == (WebhookDeliveryStatus.PENDING, 1, 503)
        assert d.next_attempt_at is not None
        assert d.next_attempt_at - datetime.now(UTC) > timedelta(seconds=20)  # first backoff 30 s
    await run(fresh_runtime)
    assert len(receiver.requests) == 1  # not due yet

    # Simulate the remaining attempts having been used up.
    monkeypatch.setattr(get_settings(), "webhook_max_attempts", 2)
    async with get_sessionmaker()() as s:
        d = await s.scalar(select(WebhookDelivery))
        assert d is not None
        d.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        await s.commit()
    await run(fresh_runtime)
    failed = (
        await c.get(f"{API}/integrations/webhooks/{hook['id']}/deliveries?status=failed")
    ).json()
    assert len(failed) == 1 and failed[0]["attempts"] == 2 and failed[0]["last_error"] == "HTTP 503"
    info = next(
        h for h in (await c.get(f"{API}/integrations/webhooks")).json() if h["id"] == hook["id"]
    )
    assert info["failed"] == 1 and info["consecutive_failures"] == 2

    receiver.status = 200
    retried = await c.post(f"{API}/integrations/webhooks/{hook['id']}/retry")
    assert retried.json() == {"queued": 1}
    await run(fresh_runtime)
    delivered = (await c.get(f"{API}/integrations/webhooks/{hook['id']}/deliveries")).json()
    assert [d["status"] for d in delivered] == ["delivered"]
    assert len(receiver.requests) == 3
    # The receiver can de-duplicate on X-ITW-Delivery: the same id on every attempt.
    assert len({r.headers["x-itw-delivery"] for r in receiver.requests}) == 1


async def test_endpoints_are_switched_off_after_repeated_failures(
    db_client: AsyncClient,
    receiver: Receiver,
    fresh_runtime: TelemetryRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c = db_client
    _, asset_id = await setup(c)
    hook = await endpoint(c, events=["incident.created"])
    monkeypatch.setattr(get_settings(), "webhook_disable_after_failures", 2)
    receiver.status = 500
    await create(c, f"{API}/incidents", asset_id=asset_id, title="Leak A")
    await create(c, f"{API}/incidents", asset_id=asset_id, title="Leak B")
    await run(fresh_runtime)
    info = next(
        h for h in (await c.get(f"{API}/integrations/webhooks")).json() if h["id"] == hook["id"]
    )
    assert info["enabled"] is False and "consecutive failed" in info["disabled_reason"]
    # Re-enabling clears the failure count and starts from now (no backlog flood).
    resp = await c.patch(f"{API}/integrations/webhooks/{hook['id']}", json={"enabled": True})
    assert resp.json()["enabled"] is True and resp.json()["consecutive_failures"] == 0


async def test_test_action_and_secret_rotation(db_client: AsyncClient, receiver: Receiver) -> None:
    c = db_client
    hook = await endpoint(c)
    sent = (await c.post(f"{API}/integrations/webhooks/{hook['id']}/test")).json()
    assert sent["status"] == "delivered" and sent["is_test"] is True
    first = receiver.requests[-1]
    assert first.headers["x-itw-event"] == "webhook.test"
    assert webhooks.verify_signature(
        hook["secret"], first.headers["x-itw-signature"], first.content
    )

    rotated = (await c.post(f"{API}/integrations/webhooks/{hook['id']}/rotate-secret")).json()
    assert rotated["secret"] != hook["secret"] and rotated["secret_version"] == 2
    await c.post(f"{API}/integrations/webhooks/{hook['id']}/test")
    second = receiver.requests[-1]
    assert webhooks.verify_signature(
        rotated["secret"], second.headers["x-itw-signature"], second.content
    )
    assert not webhooks.verify_signature(
        hook["secret"], second.headers["x-itw-signature"], second.content
    )

    receiver.status = 404
    failed = (await c.post(f"{API}/integrations/webhooks/{hook['id']}/test")).json()
    assert failed["status"] == "failed" and failed["last_status_code"] == 404  # tests never retry


async def test_events_stay_within_the_organization_and_chosen_sites(
    db_client: AsyncClient, as_user: Any, receiver: Receiver, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    site_a, asset_a = await setup(c, "SITE-A")
    _, asset_b = await setup(c, "SITE-B")
    await endpoint(c, events=["incident.created"], site_ids=[site_a])
    outsider, _ = await as_user("org_admin", org="acme")
    other_site = await create(outsider, f"{API}/sites", code="ACM-01", name="Acme")
    other_asset = await make_asset(outsider, other_site["id"], tag="PMP-9")
    await create(outsider, f"{API}/incidents", asset_id=other_asset["id"], title="Theirs")
    await create(c, f"{API}/incidents", asset_id=asset_b, title="Other site")
    mine = await create(c, f"{API}/incidents", asset_id=asset_a, title="Mine")
    await run(fresh_runtime)
    delivered = [json.loads(r.content)["data"]["incident_id"] for r in receiver.requests]
    assert delivered == [mine["id"]]
    # Another organization cannot see or touch the endpoint.
    async with get_sessionmaker()() as s:
        hook_id = await s.scalar(select(WebhookEndpoint.id))
    assert (await outsider.get(f"{API}/integrations/webhooks")).json() == []
    assert (await outsider.post(f"{API}/integrations/webhooks/{hook_id}/test")).status_code == 404


async def test_webhook_urls_are_checked(
    db_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "webhook_allow_private_targets", False)
    for url, message in (
        ("http://hooks.example.test/x", "https"),
        ("https://127.0.0.1/x", "private"),
        ("https://169.254.169.254/latest", "private"),
    ):
        resp = await db_client.post(
            f"{API}/integrations/webhooks",
            json={"name": "x", "url": url, "events": ["incident.created"]},
        )
        assert resp.status_code == 422 and message in resp.text, url
    resp = await db_client.post(
        f"{API}/integrations/webhooks",
        json={"name": "x", "url": "https://8.8.8.8/x", "events": ["nope"]},
    )
    assert resp.status_code == 422


async def test_old_request_logs_and_connector_events_are_pruned(db_client: AsyncClient) -> None:
    site_id, _ = await setup(db_client)
    integration = await create(
        db_client,
        f"{API}/integrations",
        kind="simulated",
        name="Sim",
        site_id=site_id,
        config={"interval_s": 5},
    )
    key = await create(
        db_client,
        f"{API}/integrations/api-keys",
        name="Reader",
        scopes=["machines:read"],
        all_sites=True,
    )
    now = datetime.now(UTC)
    old = now - timedelta(days=40)
    integration_id, key_id = uuid.UUID(integration["id"]), uuid.UUID(key["id"])
    async with get_sessionmaker()() as session:
        for at in (old, now):
            session.add(
                IntegrationEvent(
                    integration_id=integration_id, at=at, level="info", kind="sync", message="m"
                )
            )
            session.add(
                ApiRequest(
                    api_key_id=key_id,
                    at=at,
                    method="GET",
                    path="/x",
                    status_code=200,
                    duration_ms=1,
                )
            )
        await session.commit()
        await webhooks.prune(session, request_retention_days=30)
        events = await session.scalar(
            select(func.count())
            .select_from(IntegrationEvent)
            .where(
                IntegrationEvent.integration_id == integration_id, IntegrationEvent.message == "m"
            )
        )
        requests = await session.scalar(
            select(func.count()).select_from(ApiRequest).where(ApiRequest.api_key_id == key_id)
        )
    assert events == 1  # only the recent one is kept
    assert requests == 1
