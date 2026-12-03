"""Mobile push (milestone 13): device registration, delivery through the Expo push service
(a mocked transport — no real service is contacted), lock-screen privacy and token hygiene."""

import json
import uuid
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.db.session import get_sessionmaker
from app.models.operations import AlertSeverity, Notification
from app.models.push import PushDevice
from app.operations.notify import NotificationService, build_channels
from app.operations.push import GENERIC_BODY, PushChannel, build_message, mask_token
from app.telemetry.runtime import TelemetryRuntime
from tests.test_operations_api import as_user, fleet, user

API = "/api/v1"
TOKEN_A = "ExponentPushToken[aaaaaaaaaaaaaaaaaaaaaa]"  # noqa: S105 - fake push token
TOKEN_B = "ExponentPushToken[bbbbbbbbbbbbbbbbbbbbbb]"  # noqa: S105 - fake push token


class FakeExpo:
    """Records requests and answers like the Expo push API."""

    def __init__(self, errors: dict[str, str] | None = None, status: int = 200) -> None:
        self.requests: list[list[dict[str, Any]]] = []
        self.headers: list[httpx.Headers] = []
        self.errors = errors or {}
        self.status = status

    def handler(self, request: httpx.Request) -> httpx.Response:
        messages = json.loads(request.content)
        self.requests.append(messages)
        self.headers.append(request.headers)
        if self.status != 200:
            return httpx.Response(self.status, json={"errors": [{"message": "nope"}]})
        data = []
        for m in messages:
            err = self.errors.get(m["to"])
            if err:
                data.append({"status": "error", "message": "x", "details": {"error": err}})
            else:
                data.append({"status": "ok", "id": str(uuid.uuid4())})
        return httpx.Response(200, json={"data": data})

    @property
    def messages(self) -> list[dict[str, Any]]:
        return [m for batch in self.requests for m in batch]


async def register(c: AsyncClient, uid: str, token: str, platform: str = "ios") -> httpx.Response:
    return await c.post(
        f"{API}/notifications/devices",
        json={"token": token, "platform": platform, "app_version": "1.0.0"},
        headers=as_user(uid),
    )


async def test_register_list_move_and_unregister(db_client: AsyncClient) -> None:
    c = db_client
    await fleet()
    alice = await user(c, "Alice Push", "operator")
    bob = await user(c, "Bob Push", "operator")

    r = await register(c, alice, TOKEN_A)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["push_enabled"] is False  # NOTIFICATION_CHANNELS is in_app in tests
    assert body["device"]["token_hint"] == "…aaaa"  # noqa: S105 - masked fake token
    assert body["device"]["active"] is True
    assert "token" not in body["device"]  # the full token is never returned

    # Registering again refreshes the same row.
    await register(c, alice, TOKEN_A, platform="ios")
    listed = (await c.get(f"{API}/notifications/devices", headers=as_user(alice))).json()
    assert len(listed) == 1

    # Bob signs in on Alice's phone: the token moves to Bob.
    await register(c, bob, TOKEN_A, platform="android")
    assert (await c.get(f"{API}/notifications/devices", headers=as_user(alice))).json() == []
    [moved] = (await c.get(f"{API}/notifications/devices", headers=as_user(bob))).json()
    assert moved["platform"] == "android"

    # Alice cannot remove Bob's device; Bob can. Both get 204 (no existence oracle).
    r = await c.post(
        f"{API}/notifications/devices/unregister", json={"token": TOKEN_A}, headers=as_user(alice)
    )
    assert r.status_code == 204
    assert len((await c.get(f"{API}/notifications/devices", headers=as_user(bob))).json()) == 1
    r = await c.post(
        f"{API}/notifications/devices/unregister", json={"token": TOKEN_A}, headers=as_user(bob)
    )
    assert r.status_code == 204
    assert (await c.get(f"{API}/notifications/devices", headers=as_user(bob))).json() == []


async def test_registration_validation_and_auth(
    db_client: AsyncClient, client: AsyncClient
) -> None:
    c = db_client
    await fleet()
    alice = await user(c, "Alice Val", "viewer")
    bad = await register(c, alice, "not-a-push-token-at-all")
    assert bad.status_code == 422
    bad_platform = await register(c, alice, TOKEN_A, platform="windows")
    assert bad_platform.status_code == 422
    extra = await c.post(
        f"{API}/notifications/devices",
        json={"token": TOKEN_A, "platform": "ios", "user_id": str(uuid.uuid4())},
        headers=as_user(alice),
    )
    assert extra.status_code == 422  # unknown fields (like someone else's user id) refused
    anon = await client.post(
        f"{API}/notifications/devices", json={"token": TOKEN_A, "platform": "ios"}
    )
    assert anon.status_code == 401


def _note(
    recipient: str, kind: str, title: str = "PMP-1 bearing temperature 98 °C"
) -> Notification:
    return Notification(
        id=uuid.uuid4(),
        recipient_id=uuid.UUID(recipient),
        kind=kind,
        severity=AlertSeverity.CRITICAL,
        title=title,
        body="Site PLANT-A, machine PMP-1: secret operational detail",
        entity_type="alert",
        entity_id=uuid.uuid4(),
    )


def test_message_is_lock_screen_safe() -> None:
    n = _note(str(uuid.uuid4()), "critical_alert")
    m = build_message(n, TOKEN_A)
    assert m is not None
    text = json.dumps(m)
    assert "PMP-1" not in text and "PLANT-A" not in text and "98" not in text
    assert m["title"] == "Critical alert" and m["body"] == GENERIC_BODY
    assert m["priority"] == "high" and m["channelId"] == "critical"
    assert m["data"]["entity_type"] == "alert" and m["data"]["entity_id"] == str(n.entity_id)
    # Status chatter is not pushed.
    assert build_message(_note(str(uuid.uuid4()), "incident_status"), TOKEN_A) is None
    assert mask_token(TOKEN_A) == "…aaaa"


async def test_channel_sends_to_active_devices_and_disables_dead_ones(
    db_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = db_client
    await fleet()
    alice = await user(c, "Alice Chan", "operator")
    bob = await user(c, "Bob Chan", "operator")
    await register(c, alice, TOKEN_A)
    await register(c, bob, TOKEN_B, platform="android")

    fake = FakeExpo(errors={TOKEN_B: "DeviceNotRegistered"})
    channel = PushChannel(None, transport=httpx.MockTransport(fake.handler))  # type: ignore[arg-type]
    sent = await channel.send(
        [
            _note(alice, "critical_alert"),
            _note(bob, "maintenance_due"),
            _note(alice, "work_order_status"),
        ]
    )
    assert sent == 1
    assert sorted(m["to"] for m in fake.messages) == sorted([TOKEN_A, TOKEN_B])
    assert all(m["body"] == GENERIC_BODY for m in fake.messages)
    assert "authorization" not in fake.headers[0]  # no EXPO_ACCESS_TOKEN configured

    async with get_sessionmaker()() as s:
        dead = await s.scalar(select(PushDevice).where(PushDevice.token == TOKEN_B))
        assert dead is not None and dead.disabled_at is not None
        assert dead.last_error == "DeviceNotRegistered"

    # A disabled device is skipped next time; re-registering revives it.
    fake.requests.clear()
    await channel.send([_note(bob, "maintenance_due")])
    assert fake.requests == []
    await register(c, bob, TOKEN_B, platform="android")
    await channel.send([_note(bob, "maintenance_due")])
    assert [m["to"] for m in fake.messages] == [TOKEN_B]


async def test_channel_survives_provider_outage(db_client: AsyncClient) -> None:
    c = db_client
    await fleet()
    alice = await user(c, "Alice Out", "operator")
    await register(c, alice, TOKEN_A)
    fake = FakeExpo(status=503)
    channel = PushChannel(None, transport=httpx.MockTransport(fake.handler))  # type: ignore[arg-type]
    assert await channel.send([_note(alice, "critical_alert")]) == 0

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    down = PushChannel(None, transport=httpx.MockTransport(boom))  # type: ignore[arg-type]
    assert await down.send([_note(alice, "critical_alert")]) == 0
    async with get_sessionmaker()() as s:
        device = await s.scalar(select(PushDevice).where(PushDevice.token == TOKEN_A))
        assert device is not None and device.disabled_at is None  # outages don't disable


async def test_incident_opened_pushes_to_responders_end_to_end(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    """The real API path: an operator opens a high-severity incident; the other responder's
    phone gets one generic push; the person who opened it gets none."""
    c = db_client
    ids = await fleet()
    alice = await user(c, "Alice E2E", "operator")
    bob = await user(c, "Bob E2E", "operator")
    await register(c, alice, TOKEN_A)
    await register(c, bob, TOKEN_B)

    fake = FakeExpo()
    channel = PushChannel(fresh_runtime.hub, transport=httpx.MockTransport(fake.handler))
    fresh_runtime.notifier = NotificationService([*fresh_runtime.notifier.channels, channel])

    r = await c.post(
        f"{API}/incidents",
        json={"asset_id": str(ids["PMP-1"]), "title": "Seal leak on PMP-1", "severity": "high"},
        headers=as_user(alice),
    )
    assert r.status_code == 201, r.text
    await channel.drain()
    [message] = fake.messages
    assert message["to"] == TOKEN_B and message["title"] == "New incident"
    assert "PMP-1" not in json.dumps(message) and "Seal leak" not in json.dumps(message)
    assert message["data"]["entity_type"] == "incident"
    assert message["data"]["entity_id"] == r.json()["id"]


def test_push_channel_is_registered() -> None:
    channels = build_channels(["in_app", "push"], hub=None)  # type: ignore[arg-type]
    assert [ch.name for ch in channels] == ["in_app", "push"]
    with pytest.raises(ValueError, match="email"):
        build_channels(["email"], hub=None)  # type: ignore[arg-type]
