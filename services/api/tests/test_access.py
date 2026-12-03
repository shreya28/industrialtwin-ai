"""Milestone 8: authentication, roles, site and organization isolation, invitations, the
append-only audit log, archived sites and the fleet overview, against a real database."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.auth.service import login_throttle
from app.db.session import get_sessionmaker
from app.main import app
from app.models import MachineReading
from app.models.enums import MachineState
from tests.conftest import TEST_PASSWORD, add_user, create

API = "/api/v1"


@pytest.fixture(autouse=True)
def _reset_throttle() -> None:
    login_throttle.reset()


def anonymous() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def two_sites(c: AsyncClient) -> dict[str, dict[str, Any]]:
    """Sites A and B, one pump each, created by the platform admin through the API."""
    out: dict[str, dict[str, Any]] = {}
    for code in ("SITE-A", "SITE-B"):
        site = await create(c, f"{API}/sites", code=code, name=f"Plant {code[-1]}")
        asset = await create(
            c, f"{API}/assets", site_id=site["id"], tag="PMP-1", name="Pump", asset_type="pump"
        )
        out[code] = {"site": site["id"], "asset": asset["id"]}
    return out


# --- authentication ------------------------------------------------------------------------

PROTECTED = [
    "/sites",
    "/assets",
    "/machines",
    "/fleet/overview",
    "/alerts",
    "/incidents",
    "/work-orders",
    "/users",
    "/audit",
    "/organization",
    "/notifications",
    "/operations/summary",
    "/dashboard/overview",
    "/analytics/energy",
    "/analytics/recommendations",
    "/analytics/report.csv",
    "/auth/me",
    "/integrations",
    "/integrations/health",
    "/integrations/api-keys",
    "/integrations/webhooks",
    "/integrations/export/machines",
]


@pytest.mark.parametrize("path", PROTECTED)
async def test_protected_routes_require_sign_in(db_client: AsyncClient, path: str) -> None:
    async with anonymous() as c:
        r = await c.get(f"{API}{path}")
        assert r.status_code == 401, path
        assert r.headers.get("www-authenticate") == "Bearer"
        forged = await c.get(f"{API}{path}", headers={"Authorization": "Bearer forged"})
        assert forged.status_code == 401


async def test_health_stays_public(db_client: AsyncClient) -> None:
    async with anonymous() as c:
        assert (await c.get(f"{API}/health")).status_code in (200, 503)


async def test_sign_in_cookie_session_and_sign_out(db_client: AsyncClient) -> None:
    await add_user("operator", email="op@example.test")
    async with anonymous() as c:
        bad = await c.post(
            f"{API}/auth/login", json={"email": "op@example.test", "password": "wrong-password!"}
        )
        assert bad.status_code == 401 and bad.json()["detail"] == "Email or password is incorrect"
        nobody = await c.post(
            f"{API}/auth/login", json={"email": "nobody@example.test", "password": "x" * 12}
        )
        assert nobody.json()["detail"] == bad.json()["detail"]  # no account enumeration

        r = await c.post(
            f"{API}/auth/login", json={"email": "OP@example.test", "password": TEST_PASSWORD}
        )
        assert r.status_code == 200 and r.json()["token"] is None  # cookie only by default
        cookie = r.headers["set-cookie"].lower()
        assert "itw_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie
        me = (await c.get(f"{API}/auth/me")).json()
        assert me["user"]["role"] == "operator" and "incidents.create" in me["permissions"]
        assert "work_orders.manage" not in me["permissions"]

        # Cookie-authenticated changes from another origin are refused (CSRF).
        evil = await c.post(f"{API}/auth/logout", headers={"Origin": "https://evil.example"})
        assert evil.status_code == 403
        assert (await c.post(f"{API}/auth/logout")).status_code == 204
        assert (await c.get(f"{API}/auth/me")).status_code == 401


async def test_bearer_token_on_request_and_throttle(db_client: AsyncClient) -> None:
    await add_user("viewer", email="bot@example.test")
    async with anonymous() as c:
        r = await c.post(
            f"{API}/auth/login",
            json={"email": "bot@example.test", "password": TEST_PASSWORD, "issue_token": True},
        )
        token = r.json()["token"]
        c.cookies.clear()
        me = await c.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        for _ in range(5):
            await c.post(
                f"{API}/auth/login", json={"email": "bot@example.test", "password": "nope" * 3}
            )
        locked = await c.post(
            f"{API}/auth/login", json={"email": "bot@example.test", "password": TEST_PASSWORD}
        )
        assert locked.status_code == 429


async def test_password_change_revokes_other_sessions(db_client: AsyncClient, as_user: Any) -> None:
    c, u = await as_user("operator")
    async with anonymous() as other:
        await other.post(f"{API}/auth/login", json={"email": u.email, "password": TEST_PASSWORD})
        assert (await other.get(f"{API}/auth/me")).status_code == 200
        short = await c.post(
            f"{API}/auth/password",
            json={"current_password": TEST_PASSWORD, "new_password": "short"},
        )
        assert short.status_code == 422
        wrong = await c.post(
            f"{API}/auth/password",
            json={"current_password": "not-it-at-all", "new_password": "a much longer secret"},
        )
        assert wrong.status_code == 403
        ok = await c.post(
            f"{API}/auth/password",
            json={"current_password": TEST_PASSWORD, "new_password": "a much longer secret"},
        )
        assert ok.status_code == 204
        assert (await c.get(f"{API}/auth/me")).status_code == 200  # this session survives
        assert (await other.get(f"{API}/auth/me")).status_code == 401


# --- invitations and team management -------------------------------------------------------


async def test_invitation_flow(db_client: AsyncClient) -> None:
    c = db_client
    sites = await two_sites(c)
    r = await c.post(
        f"{API}/users/invitations",
        json={
            "name": "Ola Operator",
            "email": "ola@example.test",
            "role": "operator",
            "site_ids": [sites["SITE-A"]["site"]],
        },
    )
    assert r.status_code == 201, r.text
    invite = r.json()
    assert invite["user"]["status"] == "invited"
    token = parse_qs(urlparse(invite["invitation_url"]).query)["token"][0]
    dup = await c.post(
        f"{API}/users/invitations",
        json={
            "name": "Again",
            "email": "OLA@example.test",
            "role": "viewer",
            "site_ids": [sites["SITE-A"]["site"]],
        },
    )
    assert dup.status_code == 409

    async with anonymous() as guest:
        preview = (await guest.get(f"{API}/auth/invitations/{token}")).json()
        assert (preview["email"], preview["role"]) == ("ola@example.test", "operator")
        weak = await guest.post(
            f"{API}/auth/invitations/accept", json={"token": token, "password": "short"}
        )
        assert weak.status_code == 422
        ok = await guest.post(
            f"{API}/auth/invitations/accept",
            json={"token": token, "password": "a long enough passphrase"},
        )
        assert ok.status_code == 200
        assert [s["code"] for s in ok.json()["sites"]] == ["SITE-A"]
        assert ok.json()["token"] is None  # browsers get the cookie only
        assert "itw_session" in ok.headers.get("set-cookie", "")
        reused = await guest.post(
            f"{API}/auth/invitations/accept",
            json={"token": token, "password": "a long enough passphrase"},
        )
        assert reused.status_code == 404
        assert (await guest.get(f"{API}/auth/invitations/{'x' * 43}")).status_code == 404

    member = (await c.get(f"{API}/users/{invite['user']['id']}")).json()
    assert member["status"] == "active"
    actions = [a["action"] for a in (await c.get(f"{API}/audit")).json()["items"]]
    assert "user.invited" in actions and "user.invitation_accepted" in actions


async def test_site_manager_manages_only_lower_roles_on_own_sites(
    db_client: AsyncClient, as_user: Any
) -> None:
    sites = await two_sites(db_client)
    a, b = sites["SITE-A"]["site"], sites["SITE-B"]["site"]
    mgr, _ = await as_user("site_manager", sites=[a])

    def invite(role: str, site_ids: list[str], email: str) -> dict[str, Any]:
        return {"name": "New Person", "email": email, "role": role, "site_ids": site_ids}

    ok = await mgr.post(f"{API}/users/invitations", json=invite("operator", [a], "o@x.test"))
    assert ok.status_code == 201
    peer = await mgr.post(f"{API}/users/invitations", json=invite("site_manager", [a], "m@x.test"))
    assert peer.status_code == 403
    admin = await mgr.post(f"{API}/users/invitations", json=invite("org_admin", [], "a@x.test"))
    assert admin.status_code == 403
    elsewhere = await mgr.post(f"{API}/users/invitations", json=invite("viewer", [b], "v@x.test"))
    assert elsewhere.status_code in (403, 404)

    # Someone who also works on site B is beyond this manager.
    _, both = await as_user("operator", sites=[a, b])
    r = await mgr.patch(f"{API}/users/{both.id}", json={"role": "viewer"})
    assert r.status_code == 403
    # Nobody changes their own role.
    me = (await mgr.get(f"{API}/auth/me")).json()["user"]["id"]
    assert (await mgr.patch(f"{API}/users/{me}", json={"role": "org_admin"})).status_code == 403
    # Operators cannot manage anyone.
    op, _ = await as_user("operator", sites=[a])
    assert (
        await op.post(f"{API}/users/invitations", json=invite("viewer", [a], "w@x.test"))
    ).status_code == 403


async def test_deactivation_ends_sessions(db_client: AsyncClient, as_user: Any) -> None:
    sites = await two_sites(db_client)
    client, user = await as_user("operator", sites=[sites["SITE-A"]["site"]])
    assert (await client.get(f"{API}/auth/me")).status_code == 200
    r = await db_client.patch(f"{API}/users/{user.id}", json={"active": False})
    assert r.status_code == 200 and r.json()["status"] == "deactivated"
    assert (await client.get(f"{API}/auth/me")).status_code == 401
    async with anonymous() as c:
        login = await c.post(
            f"{API}/auth/login", json={"email": user.email, "password": TEST_PASSWORD}
        )
        assert login.status_code == 401


# --- role permissions ----------------------------------------------------------------------


async def test_role_permissions_are_enforced(db_client: AsyncClient, as_user: Any) -> None:
    sites = await two_sites(db_client)
    site, asset = sites["SITE-A"]["site"], sites["SITE-A"]["asset"]
    viewer, _ = await as_user("viewer", sites=[site])
    operator, op_user = await as_user("operator", sites=[site])
    engineer, eng_user = await as_user("maintenance_engineer", sites=[site])
    manager, _ = await as_user("site_manager", sites=[site])
    incident = {"asset_id": asset, "title": "Seal leak", "severity": "warning"}
    work_order = {
        "asset_id": asset,
        "title": "Replace seal",
        "issue": "Leak",
        "recommended_action": "Replace the mechanical seal",
    }

    # Viewers only look.
    assert (await viewer.get(f"{API}/assets/{asset}")).status_code == 200
    assert (await viewer.post(f"{API}/incidents", json=incident)).status_code == 403
    assert (await viewer.get(f"{API}/audit")).status_code == 403
    # Operators open incidents but do not plan maintenance.
    assert (await operator.post(f"{API}/incidents", json=incident)).status_code == 201
    assert (await operator.post(f"{API}/work-orders", json=work_order)).status_code == 403
    # Engineers plan maintenance for themselves, not for others.
    mine = await engineer.post(
        f"{API}/work-orders", json={**work_order, "assignee_id": eng_user.id}
    )
    assert mine.status_code == 201
    theirs = await engineer.post(
        f"{API}/work-orders", json={**work_order, "assignee_id": op_user.id}
    )
    assert theirs.status_code == 403
    # Machine configuration is for site managers and admins.
    patch = {"name": "Feed pump"}
    assert (await engineer.patch(f"{API}/assets/{asset}", json=patch)).status_code == 403
    assert (await manager.patch(f"{API}/assets/{asset}", json=patch)).status_code == 200
    # Organization settings and new sites are for admins only.
    assert (
        await manager.post(f"{API}/sites", json={"code": "X-1", "name": "X"})
    ).status_code == 403
    assert (await manager.patch(f"{API}/organization", json={"name": "Mine"})).status_code == 403
    assert (await manager.post(f"{API}/sites/{site}/archive")).status_code == 403
    assert (await manager.get(f"{API}/audit")).status_code == 200


async def test_roles_endpoint_describes_permissions(db_client: AsyncClient) -> None:
    roles = (await db_client.get(f"{API}/auth/roles")).json()
    by_role = {r["role"]: set(r["permissions"]) for r in roles["roles"]}
    assert list(by_role) == [
        "org_admin",
        "site_manager",
        "maintenance_engineer",
        "operator",
        "viewer",
    ]
    assert by_role["viewer"] == {"site.view"}
    assert by_role["site_manager"] < by_role["org_admin"]
    assert "platform.control" not in by_role["site_manager"]


# --- site and organization isolation -------------------------------------------------------


async def test_site_isolation(db_client: AsyncClient, as_user: Any) -> None:
    sites = await two_sites(db_client)
    a, b = sites["SITE-A"], sites["SITE-B"]
    c, _ = await as_user("site_manager", sites=[a["site"]])

    assert [s["code"] for s in (await c.get(f"{API}/sites")).json()["items"]] == ["SITE-A"]
    assert [x["id"] for x in (await c.get(f"{API}/assets")).json()["items"]] == [a["asset"]]
    assert (await c.get(f"{API}/machines")).json()["total"] == 1
    for path in (
        f"/sites/{b['site']}",
        f"/assets/{b['asset']}",
        f"/machines/{b['asset']}",
        f"/machines/{b['asset']}/readings",
        f"/operations/machines/{b['asset']}/timeline",
    ):
        assert (await c.get(f"{API}{path}")).status_code == 404, path
    # Asking for another site's lists is the same as asking for a missing site.
    assert (await c.get(f"{API}/assets", params={"site_id": b["site"]})).status_code == 404
    assert (await c.get(f"{API}/fleet/overview", params={"site_id": b["site"]})).status_code == 404
    # Writes against site B are refused as if it did not exist.
    incident = {"asset_id": b["asset"], "title": "Not mine", "severity": "warning"}
    assert (await c.post(f"{API}/incidents", json=incident)).status_code == 404
    assert (await c.patch(f"{API}/assets/{b['asset']}", json={"name": "x"})).status_code == 404
    body = {"site_id": b["site"], "tag": "NEW-1", "name": "New", "asset_type": "fan"}
    # Same answer as for a site that does not exist.
    assert (await c.post(f"{API}/assets", json=body)).status_code == 422

    # Records on site B created by the admin stay invisible.
    inc = await create(
        db_client, f"{API}/incidents", asset_id=b["asset"], title="B issue", severity="high"
    )
    assert (await c.get(f"{API}/incidents")).json()["total"] == 0
    assert (await c.get(f"{API}/incidents/{inc['id']}")).status_code == 404
    audit = (await c.get(f"{API}/audit")).json()["items"]
    assert all(e["site_code"] in (None, "SITE-A") for e in audit)
    assert not any(e["entity_id"] == inc["id"] for e in audit)


async def test_organization_isolation(db_client: AsyncClient, as_user: Any) -> None:
    sites = await two_sites(db_client)
    acme, acme_admin = await as_user("org_admin", org="acme")
    own = await create(acme, f"{API}/sites", code="ACME-1", name="Acme plant")

    assert [s["code"] for s in (await acme.get(f"{API}/sites")).json()["items"]] == ["ACME-1"]
    assert (await acme.get(f"{API}/sites/{sites['SITE-A']['site']}")).status_code == 404
    assert (await acme.get(f"{API}/assets/{sites['SITE-A']['asset']}")).status_code == 404
    platform_admin = db_client.user  # type: ignore[attr-defined]
    assert (await acme.get(f"{API}/users/{platform_admin.id}")).status_code == 404
    r = await acme.patch(f"{API}/users/{platform_admin.id}", json={"active": False})
    assert r.status_code == 404
    emails = [u["email"] for u in (await acme.get(f"{API}/users")).json()["items"]]
    assert emails == [acme_admin.email]
    assert all(
        e["organization_id"] == acme_admin.organization_id
        for e in (await acme.get(f"{API}/audit")).json()["items"]
    )
    # Site codes are unique across organizations (telemetry topics name them).
    clash = await acme.post(f"{API}/sites", json={"code": "SITE-A", "name": "Clash"})
    assert clash.status_code == 409
    # And the other way round.
    assert (await db_client.get(f"{API}/sites/{own['id']}")).status_code == 404
    org = (await acme.get(f"{API}/organization")).json()
    assert org["slug"] == "acme"


async def test_platform_controls_are_limited_to_the_platform_org(as_user: Any) -> None:
    acme, _ = await as_user("org_admin", org="acme")
    assert (await acme.post(f"{API}/alerts/evaluate")).status_code == 403
    assert (await acme.post(f"{API}/predictions/run")).status_code == 403
    assert (await acme.post(f"{API}/simulator/start")).status_code == 403
    manager, _ = await as_user("site_manager")
    assert (await manager.post(f"{API}/alerts/evaluate")).status_code == 403


# --- archived sites ------------------------------------------------------------------------


async def test_archived_site_is_read_only(db_client: AsyncClient) -> None:
    c = db_client
    sites = await two_sites(c)
    b = sites["SITE-B"]
    r = await c.post(f"{API}/sites/{b['site']}/archive")
    assert r.status_code == 200 and r.json()["archived_at"]
    codes = [s["code"] for s in (await c.get(f"{API}/sites")).json()["items"]]
    assert codes == ["SITE-A"]
    every = await c.get(f"{API}/sites", params={"include_archived": True})
    assert len(every.json()["items"]) == 2
    assert (await c.get(f"{API}/assets/{b['asset']}")).status_code == 200  # still readable
    assert (await c.patch(f"{API}/assets/{b['asset']}", json={"name": "x"})).status_code == 409
    incident = {"asset_id": b["asset"], "title": "Late", "severity": "warning"}
    assert (await c.post(f"{API}/incidents", json=incident)).status_code == 409
    assert (await c.delete(f"{API}/sites/{b['site']}")).status_code == 409  # assets remain
    assert (await c.post(f"{API}/sites/{b['site']}/restore")).status_code == 200
    assert (await c.patch(f"{API}/assets/{b['asset']}", json={"name": "x"})).status_code == 200
    actions = [a["action"] for a in (await c.get(f"{API}/audit")).json()["items"]]
    assert "site.archived" in actions and "site.restored" in actions


# --- audit log -----------------------------------------------------------------------------


async def test_audit_log_is_append_only(db_client: AsyncClient) -> None:
    await two_sites(db_client)
    async with get_sessionmaker()() as s:
        for stmt in ("UPDATE audit_log SET action = 'tampered'", "DELETE FROM audit_log"):
            with pytest.raises(DBAPIError, match="append-only"):
                await s.execute(text(stmt))
            await s.rollback()
        count = await s.scalar(text("SELECT count(*) FROM audit_log"))
    assert count and count >= 4  # two sites and two assets


async def test_audit_search_and_filters(db_client: AsyncClient) -> None:
    c = db_client
    sites = await two_sites(c)
    await c.patch(f"{API}/assets/{sites['SITE-A']['asset']}", json={"name": "Feed pump"})
    page = (await c.get(f"{API}/audit", params={"action": "asset."})).json()
    assert {e["action"] for e in page["items"]} == {"asset.created", "asset.updated"}
    only_a = (await c.get(f"{API}/audit", params={"site_id": sites["SITE-A"]["site"]})).json()
    assert {e["site_code"] for e in only_a["items"]} == {"SITE-A"}
    found = (await c.get(f"{API}/audit", params={"q": "Feed pump"})).json()["items"]
    assert [e["action"] for e in found] == ["asset.updated"]
    assert found[0]["changes"]["name"] == ["Pump", "Feed pump"]
    assert found[0]["actor"]["name"] == "Test Admin"
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert (await c.get(f"{API}/audit", params={"start": future})).json()["total"] == 0


# --- fleet overview ------------------------------------------------------------------------


async def test_fleet_overview_uses_real_data_and_labels_gaps(
    db_client: AsyncClient, as_user: Any
) -> None:
    c = db_client
    sites = await two_sites(c)
    a = uuid.UUID(sites["SITE-A"]["asset"])
    now = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=5)
    async with get_sessionmaker()() as s:
        for minute in range(3):  # three minutes at 12 kW and 60 % utilization
            for sec in (0, 30):
                s.add(
                    MachineReading(
                        asset_id=a,
                        time=now + timedelta(minutes=minute, seconds=sec),
                        id=uuid.uuid4(),
                        power_kw=12.0,
                        utilization_pct=60.0,
                        state=MachineState.NORMAL,
                    )
                )
        await s.commit()
    await create(c, f"{API}/incidents", asset_id=str(a), title="Seal leak", severity="high")

    data = (await c.get(f"{API}/fleet/overview")).json()
    assert data["totals"]["sites"] == 2 and data["totals"]["machines"] == 2
    assert data["totals"]["open_incidents"] == 1
    by_code = {s["code"]: s for s in data["sites"]}
    energy = by_code["SITE-A"]["energy"]
    assert energy["energy_kwh"] == pytest.approx(0.6)  # 3 minutes x 12 kW / 60
    assert energy["utilization_pct"] == pytest.approx(60.0)
    assert energy["machines_reporting"] == 1
    assert by_code["SITE-B"]["energy"]["energy_kwh"] is None  # no data, no number
    assert by_code["SITE-A"]["health"]["mean_health_pct"] is None  # no predictions yet
    assert by_code["SITE-A"]["incidents_opened"] == 1
    assert {u["metric"] for u in data["unavailable"]} >= {"operational_efficiency"}

    filtered = await c.get(f"{API}/fleet/overview", params={"machine_type": "fan"})
    assert filtered.json()["totals"]["machines"] == 0
    bad = await c.get(
        f"{API}/fleet/overview",
        params={"start": (now - timedelta(days=40)).isoformat(), "end": now.isoformat()},
    )
    assert bad.status_code == 422

    viewer, _ = await as_user("viewer", sites=[sites["SITE-B"]["site"]])
    theirs = (await viewer.get(f"{API}/fleet/overview")).json()
    assert [s["code"] for s in theirs["sites"]] == ["SITE-B"]
    assert theirs["totals"]["open_incidents"] == 0
