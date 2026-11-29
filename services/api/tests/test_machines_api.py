from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient

from app.telemetry.runtime import TelemetryRuntime
from tests.telemetry_helpers import message, register_test_fleet, topic


async def _ingest(runtime: TelemetryRuntime, *items: tuple[str, bytes]) -> None:
    for machine_id, payload in items:
        await runtime.ingest.handle_message(topic(machine_id), payload)
    await runtime.ingest.drain()


async def _machines(c: AsyncClient, **params: str) -> dict[str, dict[str, Any]]:
    resp = await c.get("/api/v1/machines", params=params)
    assert resp.status_code == 200, resp.text
    return {m["machine_id"]: m for m in resp.json()["items"]}


async def test_list_machines_with_state_and_latest(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    await _ingest(
        fresh_runtime,
        ("PMP-1", message(seconds_ago=2, temperature_c=50)),
        ("PMP-1", message(seconds_ago=1, temperature_c=72)),
    )
    machines = await _machines(db_client)
    assert set(machines) == {"PMP-1", "FAN-1"}

    pump = machines["PMP-1"]
    assert pump["state"] == "warning"
    assert pump["latest"]["metrics"]["temperature_c"] == 72  # newest reading
    assert pump["factory_id"] == "TEST-PLANT"

    fan = machines["FAN-1"]  # registered but never reported
    assert fan["state"] == "offline"
    assert fan["latest"] is None
    assert fan["reasons"] == ["no telemetry received yet"]

    assert set(await _machines(db_client, state="warning")) == {"PMP-1"}
    assert set(await _machines(db_client, machine_type="fan")) == {"FAN-1"}
    assert await _machines(db_client, factory_id="NOPE") == {}
    assert (await db_client.get("/api/v1/machines", params={"state": "on_fire"})).status_code == 422


async def test_machine_detail_includes_limits(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    pump = (await _machines(db_client))["PMP-1"]
    resp = await db_client.get(f"/api/v1/machines/{pump['id']}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["limits"]["temperature_c"] == {
        "warn_low": None,
        "alarm_low": None,
        "warn_high": 70.0,
        "alarm_high": 80.0,
    }
    assert body["rated_power_kw"] == 15
    assert (
        await db_client.get(f"/api/v1/machines/{'0' * 8}-0000-0000-0000-{'0' * 12}")
    ).status_code == 404


async def test_readings_raw_and_bucketed(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    t0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    await _ingest(
        fresh_runtime,
        *[
            ("PMP-1", message(at=t0 + timedelta(seconds=s), temperature_c=50 + s))
            for s in range(20)
        ],
    )
    pump = (await _machines(db_client))["PMP-1"]
    url = f"/api/v1/machines/{pump['id']}/readings"
    window = {"start": t0.isoformat(), "end": (t0 + timedelta(minutes=1)).isoformat()}

    body = (await db_client.get(url, params=window)).json()
    assert body["count"] == 20 and not body["truncated"]
    assert [r["temperature_c"] for r in body["readings"][:3]] == [50, 51, 52]
    assert body["readings"][0]["state"] == "normal"

    limited = (await db_client.get(url, params={**window, "limit": 5})).json()
    assert (limited["count"], limited["truncated"]) == (5, True)

    buckets = (await db_client.get(url, params={**window, "bucket_s": 10})).json()
    assert buckets["bucket_s"] == 10
    assert [r["temperature_c"] for r in buckets["readings"]] == [54.5, 64.5]  # averages
    assert buckets["readings"][0]["state"] is None

    too_long = {"start": t0.isoformat(), "end": (t0 + timedelta(days=8)).isoformat()}
    assert (await db_client.get(url, params=too_long)).status_code == 422


async def test_sensors_latest_lists_only_reporting_machines(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    await _ingest(fresh_runtime, ("FAN-1", message("FAN-1", power_kw=9.5)))
    resp = await db_client.get("/api/v1/sensors/latest")
    assert resp.status_code == 200
    [latest] = resp.json()
    assert (latest["machine_id"], latest["metrics"]["power_kw"], latest["state"]) == (
        "FAN-1",
        9.5,
        "normal",
    )


async def test_dashboard_overview_is_computed_from_data(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    empty = (await db_client.get("/api/v1/dashboard/overview")).json()
    assert empty["total_machines"] == 0 and empty["average_temperature_c"] is None

    await register_test_fleet()
    await _ingest(
        fresh_runtime,
        ("PMP-1", message(temperature_c=60, power_kw=12)),
        ("FAN-1", message("FAN-1", temperature_c=90, power_kw=8)),  # critical
    )
    body = (await db_client.get("/api/v1/dashboard/overview")).json()
    assert body["total_machines"] == 2
    assert body["operational_machines"] == 2
    assert (body["critical_machines"], body["warning_machines"]) == (1, 0)
    assert body["states"] == {"normal": 1, "degraded": 0, "warning": 0, "critical": 1, "offline": 0}
    assert body["average_temperature_c"] == 75
    assert body["total_power_kw"] == 20
    assert body["ingest"]["stored"] == 2
    assert body["simulator"] is None


async def test_latest_includes_simulator_health_when_present(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    await _ingest(
        fresh_runtime,
        ("PMP-1", message(sim_health=0.83)),
        ("FAN-1", message("FAN-1")),  # e.g. real hardware: no ground truth
    )
    machines = await _machines(db_client)
    assert machines["PMP-1"]["latest"]["sim_health"] == 0.83
    assert machines["FAN-1"]["latest"]["sim_health"] is None
    latest = {m["machine_id"]: m for m in (await db_client.get("/api/v1/sensors/latest")).json()}
    assert latest["PMP-1"]["sim_health"] == 0.83


async def test_events_report_state_changes_and_offline_gaps(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    t0 = datetime.now(UTC) - timedelta(minutes=10)
    readings = [
        message(at=t0, temperature_c=55),
        message(at=t0 + timedelta(seconds=1), temperature_c=56),  # still normal: no event
        message(at=t0 + timedelta(seconds=2), temperature_c=72),  # -> warning
        message(at=t0 + timedelta(seconds=3), temperature_c=85),  # -> critical
        # 60 s of silence (> stale threshold), then back, still critical
        message(at=t0 + timedelta(seconds=63), temperature_c=85),
        message(at=t0 + timedelta(seconds=64), temperature_c=55),  # -> normal
    ]
    await _ingest(fresh_runtime, *[("PMP-1", r) for r in readings])
    pump = (await _machines(db_client))["PMP-1"]

    resp = await db_client.get(f"/api/v1/machines/{pump['id']}/events")
    assert resp.status_code == 200
    events = [(e["kind"], e["from_state"], e["to_state"], e["duration_s"]) for e in resp.json()]
    assert events == [  # newest first
        ("state_change", "critical", "normal", None),
        ("offline", "critical", "critical", 60.0),
        ("state_change", "warning", "critical", None),
        ("state_change", "normal", "warning", None),
    ]

    limited = (
        await db_client.get(f"/api/v1/machines/{pump['id']}/events", params={"limit": 1})
    ).json()
    assert len(limited) == 1

    fan = (await _machines(db_client))["FAN-1"]
    assert (await db_client.get(f"/api/v1/machines/{fan['id']}/events")).json() == []
    missing = "00000000-0000-0000-0000-000000000000"
    assert (await db_client.get(f"/api/v1/machines/{missing}/events")).status_code == 404
