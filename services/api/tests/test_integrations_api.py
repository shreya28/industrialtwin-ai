"""Milestone 11 over HTTP: integration management and its permissions, tenant isolation,
API keys and the public API, CSV import/export and the health views."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from industrialtwin_common.messages import Metrics, TelemetryMessage
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.main import app
from app.models import ApiKey, ApiRequest, Asset, AuditLog, Sensor
from app.telemetry.runtime import TelemetryRuntime
from tests.conftest import create, make_asset, make_site

API = "/api/v1"

SIM_CONFIG = {"interval_s": 1}
MQTT_CONFIG = {
    "host": "broker.plant.example",
    "topics": ["plant/+/telemetry"],
    "machine_topic_level": 1,
    "metrics": {"temperature_c": "temp"},
}


async def setup_site(c: AsyncClient, code: str = "CHN-01", tag: str = "PMP-1") -> tuple[str, str]:
    site = await make_site(c, code=code, name=f"Plant {code}")
    asset = await make_asset(c, site["id"], tag=tag)
    return site["id"], asset["id"]


async def add_integration(c: AsyncClient, site_id: str, **overrides: Any) -> dict[str, Any]:
    body = {"kind": "simulated", "name": "Sim", "site_id": site_id, "config": SIM_CONFIG}
    return await create(c, f"{API}/integrations", **{**body, **overrides})


# --- management and permissions -----------------------------------------------------------


async def test_admin_manages_integrations_and_secrets_are_never_returned(
    db_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = db_client
    site_id, _ = await setup_site(c)
    created = await add_integration(
        c,
        site_id,
        kind="mqtt",
        name="Plant broker",
        config={**MQTT_CONFIG, "username": "itw"},
        secret_env="ITW_SECRET_PLANT_BROKER",  # noqa: S106 - a variable name, not a secret
    )
    assert created["status"] == "disabled" and created["secret_configured"] is False
    assert created["config"]["tls"] is True  # secure default filled in
    monkeypatch.setenv("ITW_SECRET_PLANT_BROKER", "super-secret-pw")
    got = (await c.get(f"{API}/integrations/{created['id']}")).json()
    assert got["secret_configured"] is True
    assert "super-secret-pw" not in (await c.get(f"{API}/integrations")).text

    patched = await c.patch(
        f"{API}/integrations/{created['id']}",
        json={"config": {**MQTT_CONFIG, "username": "itw"}, "secret_env": None},
    )
    assert patched.status_code == 422  # a username without a secret is refused
    patched = await c.patch(
        f"{API}/integrations/{created['id']}",
        json={"config": {**MQTT_CONFIG, "port": 8884}, "secret_env": None, "name": "Broker 2"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["config"]["port"] == 8884 and patched.json()["secret_env"] is None

    async with get_sessionmaker()() as s:
        actions = list(
            await s.scalars(
                select(AuditLog.action)
                .where(AuditLog.entity_type == "integration")
                .order_by(AuditLog.at)
            )
        )
        logged = (await s.scalars(select(AuditLog.changes))).all()
    assert actions == ["integration.created", "integration.updated"]
    assert "super-secret-pw" not in str(logged)

    assert (await c.delete(f"{API}/integrations/{created['id']}")).status_code == 204
    assert (await c.get(f"{API}/integrations/{created['id']}")).status_code == 404


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"kind": "simulated", "secret_env": "ITW_SECRET_X"}, "take no secret"),
        ({"kind": "mqtt", "config": {"host": "x"}}, "Invalid configuration"),
        ({"kind": "mqtt", "config": MQTT_CONFIG, "secret_env": "DATABASE_URL"}, "secret_env"),
        (
            {
                "kind": "weather",
                "config": {"provider": "openweathermap", "latitude": 1, "longitude": 2},
            },
            "API key",
        ),
    ],
)
async def test_invalid_integrations_are_refused(
    db_client: AsyncClient, body: dict[str, Any], message: str
) -> None:
    site_id, _ = await setup_site(db_client)
    payload = {"name": "x", "site_id": site_id, "config": SIM_CONFIG, **body}
    resp = await db_client.post(f"{API}/integrations", json=payload)
    assert resp.status_code == 422 and message in resp.text


async def test_integration_access_follows_role_site_and_organization(
    db_client: AsyncClient, as_user: Any
) -> None:
    c = db_client
    site_a, _ = await setup_site(c, "SITE-A", "PMP-1")
    site_b, _ = await setup_site(c, "SITE-B", "PMP-2")
    on_a = await add_integration(c, site_a, name="A")
    on_b = await add_integration(c, site_b, name="B")

    manager, _ = await as_user("site_manager", sites=[site_a])
    names = [i["name"] for i in (await manager.get(f"{API}/integrations")).json()]
    assert names == ["A"]
    assert (await manager.get(f"{API}/integrations/{on_b['id']}")).status_code == 404
    assert (await manager.get(f"{API}/integrations/{on_a['id']}/events")).status_code == 200
    # Site managers see health but cannot change, test or create integrations.
    assert (await manager.post(f"{API}/integrations/{on_a['id']}/test")).status_code == 403
    resp = await manager.post(
        f"{API}/integrations",
        json={"kind": "simulated", "name": "M", "site_id": site_a, "config": {}},
    )
    assert resp.status_code == 403
    health = (await manager.get(f"{API}/integrations/health")).json()
    assert [i["name"] for i in health["integrations"]] == ["A"]
    assert "webhooks" not in health and "api_keys" not in health

    viewer, _ = await as_user("viewer", sites=[site_a])
    assert (await viewer.get(f"{API}/integrations")).status_code == 403
    assert (await viewer.get(f"{API}/integrations/api-keys")).status_code == 403

    outsider, _ = await as_user("org_admin", org="acme")
    assert (await outsider.get(f"{API}/integrations")).json() == []
    assert (await outsider.get(f"{API}/integrations/{on_a['id']}")).status_code == 404
    assert (await outsider.delete(f"{API}/integrations/{on_a['id']}")).status_code == 404


async def test_external_sources_cannot_feed_another_organizations_machines(
    db_client: AsyncClient, as_user: Any, fresh_runtime: TelemetryRuntime
) -> None:
    site_id, _ = await setup_site(db_client)
    outsider, other = await as_user("org_admin", org="acme")
    other_site = await create(outsider, f"{API}/sites", code="ACM-01", name="Acme")
    await create(
        outsider,
        f"{API}/assets",
        site_id=other_site["id"],
        tag="PMP-9",
        name="P",
        asset_type="pump",
    )
    runtime = fresh_runtime
    await runtime.registry.refresh()

    def msg(site_code: str, tag: str) -> TelemetryMessage:
        return TelemetryMessage(
            message_id=uuid.uuid4(),
            factory_id=site_code,
            machine_id=tag,
            timestamp=datetime.now(UTC),
            seq=0,
            metrics=Metrics(temperature_c=50),
        )

    mine = uuid.UUID(db_client.user.organization_id)  # type: ignore[attr-defined]
    outcome = await runtime.ingest.submit(msg("ACM-01", "PMP-9"), source="t", organization_id=mine)
    assert outcome == "unknown"
    outcome = await runtime.ingest.submit(
        msg("CHN-01", "PMP-1"),
        source="t",
        organization_id=mine,
        site_id=uuid.UUID(other_site["id"]),
    )
    assert outcome == "unknown"  # right organization, wrong site
    ok = await runtime.ingest.submit(
        msg("CHN-01", "PMP-1"), source="t", organization_id=mine, site_id=uuid.UUID(site_id)
    )
    assert ok == "queued"
    assert runtime.ingest.sources["t"].rejected_unknown_machine == 2
    assert uuid.UUID(other.organization_id) != mine


# --- API keys and the public API ----------------------------------------------------------


async def new_key(c: AsyncClient, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"name": "ERP", "scopes": ["machines:read"], "all_sites": True}
    return await create(c, f"{API}/integrations/api-keys", **{**body, **overrides})


def keyed(key: str, header: str = "x-api-key") -> AsyncClient:
    value = f"Bearer {key}" if header == "authorization" else key
    from httpx import ASGITransport

    return AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers={header: value}
    )


async def test_api_keys_are_hashed_shown_once_and_scoped(db_client: AsyncClient) -> None:
    c = db_client
    site_a, asset_a = await setup_site(c, "SITE-A", "PMP-1")
    site_b, asset_b = await setup_site(c, "SITE-B", "PMP-2")
    created = await new_key(c, all_sites=False, site_ids=[site_a])
    key = created["key"]
    assert key.startswith("itw_") and created["prefix"] in key
    listed = (await c.get(f"{API}/integrations/api-keys")).json()
    assert len(listed) == 1 and "key" not in listed[0]
    async with get_sessionmaker()() as s:
        stored = await s.scalar(select(ApiKey))
    assert stored is not None and key not in (stored.key_hash, stored.prefix)

    for header in ("x-api-key", "authorization"):
        async with keyed(key, header) as k:
            me = (await k.get(f"{API}/public/me")).json()
            assert me["scopes"] == ["machines:read"] and [s["code"] for s in me["sites"]] == [
                "SITE-A"
            ]
    async with keyed(key) as k:
        machines = (await k.get(f"{API}/public/machines")).json()["items"]
        assert [m["tag"] for m in machines] == ["PMP-1"]
        assert (await k.get(f"{API}/public/machines/{asset_a}")).status_code == 200
        assert (await k.get(f"{API}/public/machines/{asset_b}")).status_code == 404
        assert (await k.get(f"{API}/public/machines?site_id={site_b}")).status_code == 404
        # Scopes: no telemetry or alerts with machines:read only.
        assert (await k.get(f"{API}/public/machines/{asset_a}/readings")).status_code == 403
        assert (await k.get(f"{API}/public/alerts")).status_code == 403
        # A key never works on the internal API.
        assert (await k.get(f"{API}/sites")).status_code == 401
        assert (await k.get(f"{API}/integrations")).status_code == 401
    # A user session never works on the public API.
    assert (await c.get(f"{API}/public/me")).status_code == 401

    revoked = await c.post(f"{API}/integrations/api-keys/{created['id']}/revoke")
    assert revoked.json()["active"] is False
    async with keyed(key) as k:
        assert (await k.get(f"{API}/public/me")).status_code == 401
    async with keyed(key + "x") as k:
        assert (await k.get(f"{API}/public/me")).status_code == 401


async def test_expired_keys_stop_working(db_client: AsyncClient) -> None:
    created = await new_key(
        db_client, expires_at=(datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    )
    async with get_sessionmaker()() as s:
        key = await s.get(ApiKey, uuid.UUID(created["id"]))
        assert key is not None
        key.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await s.commit()
    async with keyed(created["key"]) as k:
        assert (await k.get(f"{API}/public/me")).status_code == 401
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    resp = await db_client.post(
        f"{API}/integrations/api-keys",
        json={"name": "x", "scopes": ["machines:read"], "all_sites": True, "expires_at": past},
    )
    assert resp.status_code == 422


async def test_public_api_rate_limits_and_logs_every_keyed_request(db_client: AsyncClient) -> None:
    created = await new_key(db_client, rate_limit_per_minute=2)
    async with keyed(created["key"]) as k:
        assert (await k.get(f"{API}/public/me")).status_code == 200
        assert (await k.get(f"{API}/public/sites")).status_code == 200
        limited = await k.get(f"{API}/public/me")
    assert limited.status_code == 429 and int(limited.headers["retry-after"]) >= 1
    log = (await db_client.get(f"{API}/integrations/api-keys/{created['id']}/requests")).json()
    assert sorted(r["status_code"] for r in log) == [200, 200, 429]
    assert {r["path"] for r in log} == {f"{API}/public/me", f"{API}/public/sites"}
    assert all(created["key"] not in str(r) for r in log)
    async with get_sessionmaker()() as s:
        assert await s.scalar(select(func.count()).select_from(ApiRequest)) == 3


async def test_public_telemetry_is_validated_deduplicated_and_tenant_scoped(
    db_client: AsyncClient, as_user: Any, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    _, asset_id = await setup_site(c)
    outsider, _ = await as_user("org_admin", org="acme")
    other_site = await create(outsider, f"{API}/sites", code="ACM-01", name="Acme")
    other_asset = await create(
        outsider,
        f"{API}/assets",
        site_id=other_site["id"],
        tag="PMP-9",
        name="P",
        asset_type="pump",
    )
    await fresh_runtime.registry.refresh()
    created = await new_key(c, scopes=["telemetry:write", "telemetry:read"])
    ts = (datetime.now(UTC) - timedelta(seconds=30)).isoformat()
    readings = [
        {"machine_id": asset_id, "timestamp": ts, "metrics": {"temperature_c": 55.5}},
        {"machine_id": asset_id, "timestamp": ts, "metrics": {"temperature_c": 55.5}},
        {"machine_id": asset_id, "timestamp": ts, "metrics": {"temperature_c": 9_999}},
        {"machine_id": asset_id, "timestamp": ts, "metrics": {"oil": 1}},
        {"machine_id": other_asset["id"], "timestamp": ts, "metrics": {"temperature_c": 50}},
    ]
    async with keyed(created["key"]) as k:
        resp = await k.post(f"{API}/public/telemetry", json={"readings": readings})
        assert resp.status_code == 202, resp.text
        body = resp.json()
        assert body["accepted"] == 2 and body["rejected"] == 3
        assert [e["index"] for e in body["errors"]] == [2, 3, 4]
        assert body["errors"][2]["error"] == "machine not found"
        await fresh_runtime.ingest.drain()
        stored = (await k.get(f"{API}/public/machines/{asset_id}/readings")).json()["items"]
    assert len(stored) == 1 and stored[0]["metrics"]["temperature_c"] == 55.5
    assert stored[0]["simulated"] is False
    src = fresh_runtime.ingest.sources[f"api_key:{created['id']}"]
    assert (src.stored, src.duplicates, src.rejected_invalid) == (1, 1, 2)


async def test_only_integration_managers_create_keys(db_client: AsyncClient, as_user: Any) -> None:
    site_id, _ = await setup_site(db_client)
    manager, _ = await as_user("site_manager", sites=[site_id])
    resp = await manager.post(
        f"{API}/integrations/api-keys",
        json={"name": "x", "scopes": ["machines:read"], "all_sites": True},
    )
    assert resp.status_code == 403


# --- CSV import and export ----------------------------------------------------------------

MACHINES_CSV = """site_code,tag,name,asset_type,status,rated_power_kw,commissioned_on
CHN-01,CMP-1,Compressor 1,compressor,operational,75,2024-03-01
CHN-01,PMP-1,Pump renamed,pump,operational,,
CHN-01,FAN-1,Fan,not_a_type,operational,,
CHN-01,CMP-1,Duplicate,compressor,operational,,
NOPE-9,FAN-2,Fan 2,fan,operational,,
"""


async def test_csv_import_previews_rows_and_refuses_files_with_errors(
    db_client: AsyncClient,
) -> None:
    c = db_client
    await setup_site(c)
    preview = (
        await c.post(f"{API}/integrations/import/machines/preview", json={"csv": MACHINES_CSV})
    ).json()
    actions = {r["line"]: (r["action"], r["errors"], r["differences"]) for r in preview["rows"]}
    assert actions[2][0] == "create"
    assert actions[3] == ("conflict", [], ["name"])  # exists with a different name: not changed
    assert actions[4][0] == "error" and "asset_type" in actions[4][1][0]
    assert actions[5] == ("error", ["same machine as line 2"], [])
    assert actions[6] == ("error", ["site NOPE-9 not found"], [])
    resp = await c.post(f"{API}/integrations/import/machines/commit", json={"csv": MACHINES_CSV})
    assert resp.status_code == 422
    async with get_sessionmaker()() as s:
        assert await s.scalar(select(func.count()).select_from(Asset)) == 1  # nothing created


async def test_csv_import_creates_only_new_rows_and_round_trips_with_export(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    await setup_site(c)
    machines = "\n".join(MACHINES_CSV.splitlines()[:3]) + "\n"
    done = (
        await c.post(f"{API}/integrations/import/machines/commit", json={"csv": machines})
    ).json()
    assert done["created"] == 1 and done["counts"] == {
        "create": 1,
        "unchanged": 0,
        "conflict": 1,
        "error": 0,
    }
    sensors = (
        "site_code,machine_tag,tag,name,sensor_type,unit,sampling_rate_hz,warn_high,alarm_high,is_active\n"
        "CHN-01,CMP-1,TMP-1,Discharge temp,temperature,degC,1,90,105,true\n"
    )
    done = (await c.post(f"{API}/integrations/import/sensors/commit", json={"csv": sensors})).json()
    assert done["created"] == 1
    # The registry was refreshed, so the new machine and its limits apply to ingest at once.
    assert ("CHN-01", "CMP-1") in {
        (m.factory_id, m.machine_id) for m in fresh_runtime.registry.all()
    }
    async with get_sessionmaker()() as s:
        pump = await s.scalar(select(Asset).where(Asset.tag == "PMP-1"))
        assert pump is not None and pump.name == "Pump"  # the conflicting row did not overwrite it
        imported = await s.scalar(select(Sensor).where(Sensor.tag == "TMP-1"))
        assert imported is not None and imported.alarm_high == 105
        audited = await s.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.changes["via"].astext == "csv_import")
        )
    assert audited == 2

    for kind in ("machines", "sensors"):
        exported = await c.get(f"{API}/integrations/export/{kind}")
        assert exported.status_code == 200 and exported.headers["content-type"].startswith(
            "text/csv"
        )
        again = (
            await c.post(f"{API}/integrations/import/{kind}/preview", json={"csv": exported.text})
        ).json()
        assert again["counts"]["unchanged"] == len(again["rows"]) > 0

    bad = (
        "site_code,machine_tag,tag,name,sensor_type,unit,sampling_rate_hz,warn_high,alarm_high\n"
        "CHN-01,CMP-1,T2,x,temperature,degC,1,110,100\n"
    )
    preview = (await c.post(f"{API}/integrations/import/sensors/preview", json={"csv": bad})).json()
    assert preview["rows"][0]["errors"] == ["warn_high must be <= alarm_high"]


async def test_csv_import_and_export_respect_permissions(
    db_client: AsyncClient, as_user: Any
) -> None:
    c = db_client
    site_a, _ = await setup_site(c, "SITE-A", "PMP-1")
    await setup_site(c, "SITE-B", "PMP-2")
    viewer, _ = await as_user("viewer", sites=[site_a])
    csv_text = "site_code,tag,name,asset_type\nSITE-A,NEW-1,New,pump\n"
    assert (
        await viewer.post(f"{API}/integrations/import/machines/preview", json={"csv": csv_text})
    ).status_code == 403
    exported = (await viewer.get(f"{API}/integrations/export/machines")).text
    assert "PMP-1" in exported and "PMP-2" not in exported  # only the viewer's site
    manager, _ = await as_user("site_manager", sites=[site_a])
    other = "site_code,tag,name,asset_type\nSITE-B,NEW-2,New,pump\n"
    preview = (
        await manager.post(f"{API}/integrations/import/machines/preview", json={"csv": other})
    ).json()
    assert preview["rows"][0]["errors"] == ["site SITE-B not found"]
    malformed = await manager.post(
        f"{API}/integrations/import/machines/preview", json={"csv": "tag,name\nX,Y\n"}
    )
    assert malformed.status_code == 422 and "missing columns" in malformed.text


async def test_csv_export_neutralises_formulas(db_client: AsyncClient) -> None:
    site_id, _ = await setup_site(db_client)
    await make_asset(db_client, site_id, tag="EVIL-1", name='=HYPERLINK("x")')
    text = (await db_client.get(f"{API}/integrations/export/machines")).text
    assert "'=HYPERLINK" in text


# --- health -------------------------------------------------------------------------------


async def test_health_summarises_integrations_keys_and_webhooks(db_client: AsyncClient) -> None:
    c = db_client
    site_id, _ = await setup_site(c)
    await add_integration(c, site_id)
    await new_key(c)
    health = (await c.get(f"{API}/integrations/health")).json()
    assert health["by_status"] == {"disabled": 1}
    assert health["api_keys"]["active"] == 1 and health["webhooks"]["available"] is True
    assert "builtin_mqtt" in health  # platform organization admins see the shared ingest
    metrics = await c.get(f"{API}/integrations/metrics")
    assert 'itw_integration_up{name="Sim",kind="simulated"} 0' in metrics.text
    catalog = (await c.get(f"{API}/integrations/catalog")).json()
    assert {k["kind"] for k in catalog["kinds"]} == {"mqtt", "opcua", "simulated", "weather"}
    assert "machines:read" in {s["scope"] for s in catalog["scopes"]}


async def test_unconfigured_webhooks_report_unavailable(
    db_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "integrations_secret_key", None)
    resp = await db_client.post(
        f"{API}/integrations/webhooks",
        json={"name": "x", "url": "https://hooks.example.test/x", "events": ["incident.created"]},
    )
    assert resp.status_code == 503 and "INTEGRATIONS_SECRET_KEY" in resp.text
