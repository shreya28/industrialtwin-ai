"""WebSocket stream: authentication, per-site filtering of events, clean unsubscribe.

The Starlette test client runs the app in its own event loop; these tests hand it one
blocking portal so database setup, the app and cleanup all share that loop.
"""

import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from anyio.from_thread import BlockingPortal, start_blocking_portal
from fastapi.testclient import TestClient
from industrialtwin_common.messages import SimulatorStatus
from sqlalchemy import text, update
from starlette.websockets import WebSocketDisconnect

from app.api.access import SESSION_COOKIE, SiteRef
from app.api.v1.routes import live
from app.api.v1.routes.live import SiteView
from app.db.session import dispose_engine, get_engine, get_sessionmaker
from app.main import app
from app.models import AuthSession, Site
from app.models.operations import UserRole
from app.telemetry.runtime import TelemetryRuntime
from tests.conftest import TABLES, SignedIn, add_user

URL = "/api/v1/ws/live"


def _wait_for(condition: object, limit_s: float = 2.0) -> None:
    deadline = time.monotonic() + limit_s
    while not condition():  # type: ignore[operator]
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


@pytest.fixture
def portal(migrated_db: None) -> Iterator[BlockingPortal]:
    with start_blocking_portal() as p:
        yield p
        p.call(_cleanup)


async def _cleanup() -> None:
    async with get_engine().begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    await dispose_engine()


async def _sites(org_id: str, *codes: str) -> list[str]:
    async with get_sessionmaker()() as session:
        sites = [Site(organization_id=uuid.UUID(org_id), code=c, name=c) for c in codes]
        session.add_all(sites)
        await session.commit()
        return [str(s.id) for s in sites]


def _client(portal: BlockingPortal, user: SignedIn | None = None, **kw: Any) -> TestClient:
    if user is not None:
        kw.setdefault("headers", {"Authorization": f"Bearer {user.token}"})
    client = TestClient(app, **kw)  # no `with`: the lifespan is not needed
    client.portal = portal  # reuse the loop that owns the database engine
    return client


def _readings(*codes: str) -> dict[str, Any]:
    return {
        "type": "readings",
        "items": [{"id": str(uuid.uuid4()), "factory_id": c, "machine_id": "M"} for c in codes],
    }


def test_unauthenticated_connection_is_refused(portal: BlockingPortal) -> None:
    with pytest.raises(WebSocketDisconnect) as err:
        with _client(portal).websocket_connect(URL):
            pass
    assert err.value.code == 1008


def test_invalid_token_is_refused(portal: BlockingPortal) -> None:
    client = _client(portal, headers={"Authorization": "Bearer not-a-real-token"})
    with pytest.raises(WebSocketDisconnect) as err:
        with client.websocket_connect(URL):
            pass
    assert err.value.code == 1008


def test_cookie_from_foreign_origin_is_refused(portal: BlockingPortal) -> None:
    admin = portal.call(add_user, UserRole.ORG_ADMIN)
    client = _client(portal, cookies={SESSION_COOKIE: admin.token})
    with pytest.raises(WebSocketDisconnect) as err:
        with client.websocket_connect(URL, headers={"Origin": "https://evil.example"}):
            pass
    assert err.value.code == 1008
    # The same cookie from the web app's own origin is accepted.
    with client.websocket_connect(URL, headers={"Origin": "http://localhost:3000"}) as ws:
        assert ws.receive_json()["type"] == "hello"


def test_stream_is_filtered_to_the_callers_sites(
    portal: BlockingPortal, fresh_runtime: TelemetryRuntime
) -> None:
    fresh_runtime.simulator.status = SimulatorStatus(
        online=True, factory_id="TEST-PLANT", running=True, updated_at=datetime.now(UTC)
    )
    admin = portal.call(add_user, UserRole.ORG_ADMIN)
    site_a, _ = portal.call(_sites, admin.organization_id, "SITE-A", "SITE-B")
    operator = portal.call(lambda: add_user(UserRole.OPERATOR, sites=[site_a]))

    with _client(portal, operator).websocket_connect(URL) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["sites"] == ["SITE-A"]
        assert hello["simulator"]["running"] is True  # platform organization member

        _wait_for(lambda: fresh_runtime.hub.subscriber_count == 1)
        publish = fresh_runtime.hub.publish
        # Only SITE-A's readings get through; an all-SITE-B batch is not sent at all.
        ws.portal.call(publish, _readings("SITE-A", "SITE-B"))
        got = ws.receive_json()
        assert [i["factory_id"] for i in got["items"]] == ["SITE-A"]
        ws.portal.call(publish, _readings("SITE-B"))
        # Someone else's inbox: dropped. Own inbox: a bare signal without the recipient list.
        ws.portal.call(publish, {"type": "notifications", "recipients": [admin.id]})
        ws.portal.call(publish, {"type": "notifications", "recipients": [admin.id, operator.id]})
        assert ws.receive_json() == {"type": "notifications"}
        # Alert counts would reveal other sites' activity: only the signal is forwarded.
        ws.portal.call(publish, {"type": "alerts", "created": 3, "resolved": 1})
        assert ws.receive_json() == {"type": "alerts"}
        # Unknown event types are never forwarded.
        ws.portal.call(publish, {"type": "something_new", "secret": True})
        ws.portal.call(publish, _readings("SITE-A"))
        assert ws.receive_json()["items"][0]["factory_id"] == "SITE-A"

    _wait_for(lambda: fresh_runtime.hub.subscriber_count == 0)


def test_other_organization_sees_nothing_of_the_platform(
    portal: BlockingPortal, fresh_runtime: TelemetryRuntime
) -> None:
    fresh_runtime.simulator.status = SimulatorStatus(
        online=True, factory_id="TEST-PLANT", running=True, updated_at=datetime.now(UTC)
    )
    platform_admin = portal.call(add_user, UserRole.ORG_ADMIN)
    portal.call(_sites, platform_admin.organization_id, "PLANT-1")
    outsider = portal.call(lambda: add_user(UserRole.ORG_ADMIN, org="acme"))
    portal.call(_sites, outsider.organization_id, "ACME-1")

    with _client(portal, outsider).websocket_connect(URL) as ws:
        hello = ws.receive_json()
        assert hello == {"type": "hello", "simulator": None, "sites": ["ACME-1"]}
        _wait_for(lambda: fresh_runtime.hub.subscriber_count == 1)
        publish = fresh_runtime.hub.publish
        ws.portal.call(publish, {"type": "simulator", "status": {"running": True}})
        ws.portal.call(publish, {"type": "drift", "items": [{"kind": "x", "feature": "y"}]})
        ws.portal.call(publish, _readings("PLANT-1"))
        ws.portal.call(publish, _readings("ACME-1"))
        assert ws.receive_json()["items"][0]["factory_id"] == "ACME-1"


def test_revoked_session_is_disconnected(
    portal: BlockingPortal, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "HEARTBEAT_S", 0.2)
    user = portal.call(lambda: add_user(UserRole.VIEWER))

    async def revoke() -> None:
        async with get_sessionmaker()() as session:
            await session.execute(
                update(AuthSession)
                .where(AuthSession.user_id == uuid.UUID(user.id))
                .values(revoked_at=datetime.now(UTC))
            )
            await session.commit()

    with _client(portal, user).websocket_connect(URL) as ws:
        assert ws.receive_json()["type"] == "hello"
        portal.call(revoke)
        with pytest.raises(WebSocketDisconnect) as err:
            for _ in range(20):  # heartbeats until the re-check notices
                ws.receive_json()
        assert err.value.code == 1008


# --- the filter itself, without a connection --------------------------------------------


def _view(codes: dict[str, bool], *, platform: bool = False) -> tuple[SiteView, dict[str, str]]:
    """A SiteView over sites {code: archived}; returns it and {code: machine uuid}."""
    machines = {code: uuid.uuid4() for code in codes}
    by_id = {mid: SimpleNamespace(factory_id=code) for code, mid in machines.items()}
    registry = SimpleNamespace(get=lambda aid: by_id.get(aid))
    access = SimpleNamespace(
        user=SimpleNamespace(id=uuid.uuid4()),
        is_platform_org=platform,
        sites={uuid.uuid4(): SiteRef(uuid.uuid4(), c, c, a) for c, a in codes.items()},
    )
    view = SiteView(access, registry)  # type: ignore[arg-type]
    return view, {c: str(m) for c, m in machines.items()}


def test_site_view_filters_machine_events() -> None:
    view, ids = _view({"A": False, "B": False, "OLD": True})
    view.codes = frozenset({"A"})  # only A is visible to this caller
    assert view({"type": "state", "id": ids["A"]}) is not None
    assert view({"type": "state", "id": ids["B"]}) is None
    assert view({"type": "state", "id": "not-a-uuid"}) is None
    preds = {"type": "predictions", "items": [{"machine_id": ids["A"]}, {"machine_id": ids["B"]}]}
    assert view(preds) == {"type": "predictions", "items": [{"machine_id": ids["A"]}]}
    anomalies = {"type": "anomalies", "items": [{"machine_id": ids["B"]}]}
    assert view(anomalies) is None


def test_site_view_ignores_archived_sites_and_gates_platform_events() -> None:
    view, ids = _view({"A": False, "OLD": True})
    assert view.codes == frozenset({"A"})
    assert view({"type": "state", "id": ids["OLD"]}) is None
    assert view({"type": "simulator", "status": {}}) is None
    platform_view, _ = _view({"A": False}, platform=True)
    assert platform_view({"type": "simulator", "status": {}}) is not None
