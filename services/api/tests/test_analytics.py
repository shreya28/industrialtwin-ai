"""Milestone 9: rollup accuracy, energy and operations figures, time zones, range limits,
access control, CSV/JSON agreement, insights and the recommendation lifecycle, against a
real database. Readings are inserted directly with known values so every expected figure
can be worked out by hand."""

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text

from app.analytics import recommendations as recs
from app.analytics.rollup import bucket_floor, refresh
from app.db.session import get_sessionmaker
from app.models import Site
from app.models.analytics import Recommendation, RecommendationStatus
from app.models.operations import (
    Alert,
    AlertRule,
    AlertSeverity,
    AlertStatus,
    Incident,
    IncidentStatus,
    WorkOrder,
    WorkOrderStatus,
)
from tests.conftest import create

API = "/api/v1"

INSERT = text(
    """
    INSERT INTO machine_readings
        (asset_id, time, id, power_kw, utilization_pct, rpm, state, sim_health, received_at)
    SELECT CAST(:aid AS uuid), t, gen_random_uuid(),
           CASE WHEN CAST(:alternate AS boolean) THEN
                    CASE WHEN (extract(epoch FROM t)::bigint / CAST(:every AS int)) % 2 = 0
                         THEN CAST(:power AS float8) - 2 ELSE CAST(:power AS float8) + 2 END
                WHEN CAST(:per_util AS float8) IS NOT NULL THEN CAST(:per_util AS float8)
                     * (CASE WHEN extract(hour FROM t)::int % 2 = 0 THEN 40 ELSE 70 END)
                ELSE CAST(:power AS float8) END,
           CASE WHEN CAST(:per_util AS float8) IS NOT NULL
                THEN (CASE WHEN extract(hour FROM t)::int % 2 = 0 THEN 40 ELSE 70 END)
                ELSE CAST(:util AS float8) END,
           CAST(:rpm AS float8), CAST(:state AS text), CAST(:health AS float8),
           clock_timestamp()
    FROM generate_series(CAST(:start AS timestamptz), CAST(:end AS timestamptz)
                         - interval '1 microsecond', make_interval(secs => CAST(:every AS int)))
         AS t
    ON CONFLICT DO NOTHING
    """
)


async def readings(
    asset_id: str,
    start: datetime,
    minutes: float,
    *,
    every_s: int = 60,
    power: float | None = 10.0,
    util: float = 50.0,
    rpm: float | None = 1500.0,
    state: str = "normal",
    health: float | None = None,
    alternate: bool = False,
    per_util: float | None = None,
) -> None:
    """Readings every ``every_s`` seconds for ``minutes`` from ``start``. ``alternate``
    alternates power±2 between samples; ``per_util`` sets power = per_util x load, with
    load 40 % on even hours and 70 % on odd hours."""
    async with get_sessionmaker()() as session:
        await session.execute(
            INSERT,
            {
                "aid": asset_id,
                "start": start,
                "end": start + timedelta(minutes=minutes),
                "every": every_s,
                "power": power,
                "util": util,
                "rpm": rpm,
                "state": state,
                "health": health,
                "alternate": alternate,
                "per_util": per_util,
            },
        )
        await session.commit()


async def roll() -> dict[str, object]:
    async with get_sessionmaker()() as session:
        out = await refresh(session)
        await session.commit()
        return out


async def setup_site(
    c: AsyncClient, code: str = "SITE-A", tz: str = "UTC", n: int = 1
) -> dict[str, Any]:
    site = await create(c, f"{API}/sites", code=code, name=f"Plant {code}", timezone=tz)
    assets = [
        await create(
            c,
            f"{API}/assets",
            site_id=site["id"],
            tag=f"PMP-{i + 1}",
            name=f"Pump {i + 1}",
            asset_type="pump",
            rated_power_kw=20,
        )
        for i in range(n)
    ]
    return {"site": site["id"], "assets": [a["id"] for a in assets]}


def anchor(days_ago: int = 2) -> datetime:
    """A whole UTC hour some days back (inside the default range limits)."""
    now = datetime.now(UTC)
    return (now - timedelta(days=days_ago)).replace(minute=0, second=0, microsecond=0)


def params(start: datetime, end: datetime, **extra: Any) -> dict[str, Any]:
    return {"start": start.isoformat(), "end": end.isoformat(), **extra}


def by_tag(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["tag"]: r for r in rows}


# --- rollup accuracy --------------------------------------------------------------------------


async def test_energy_handles_sampling_rates_duplicates_and_gaps(db_client: AsyncClient) -> None:
    s = await setup_site(db_client, n=3)
    a, b, c = s["assets"]
    t0 = anchor()
    # A: 1 Hz for 30 min at 10 kW. B: every 30 s alternating 8/12 kW (minute average 10),
    # inserted twice (duplicates are dropped by the primary key). C: 10 min, 20 min gap, 10 min.
    await readings(a, t0, 30, every_s=1)
    await readings(b, t0, 30, every_s=30, alternate=True)
    await readings(b, t0, 30, every_s=30, alternate=True)
    await readings(c, t0, 10)
    await readings(c, t0 + timedelta(minutes=30), 10)
    await roll()
    end = t0 + timedelta(minutes=45)
    r = await db_client.get(f"{API}/analytics/energy", params=params(t0, end))
    assert r.status_code == 200, r.text
    body = r.json()
    m = by_tag(body["by_machine"])
    assert m["PMP-1"]["energy_kwh"] == 5.0
    assert m["PMP-2"]["energy_kwh"] == 5.0  # minute-averaged, not 8+12
    assert m["PMP-3"]["energy_kwh"] == pytest.approx(3.33, abs=0.01)  # gap not filled
    assert m["PMP-3"]["coverage_pct"] == pytest.approx(100 * 20 / 45, abs=0.1)
    assert m["PMP-1"]["peak_power_kw"] == 10.0
    assert body["totals"]["energy_kwh"] == pytest.approx(13.33, abs=0.01)
    assert body["scope"]["granularity"] == "hour"
    assert sum(p["energy_kwh"] for p in body["series"]) == pytest.approx(13.33, abs=0.02)
    assert body["totals"]["data_source"] == "real"

    ops = (await db_client.get(f"{API}/analytics/operations", params=params(t0, end))).json()
    o = by_tag(ops["by_machine"])
    assert o["PMP-3"]["figures"]["observed_hours"] == 0.75
    assert o["PMP-3"]["figures"]["uptime_hours"] == pytest.approx(0.33, abs=0.01)
    assert o["PMP-3"]["figures"]["availability_pct"] == pytest.approx(44.4, abs=0.1)
    assert o["PMP-1"]["figures"]["utilization_pct"] == 100.0


async def test_refresh_is_idempotent_and_takes_late_replays(db_client: AsyncClient) -> None:
    s = await setup_site(db_client)
    (a,) = s["assets"]
    t0 = anchor()
    await readings(a, t0, 30)
    assert (await roll())["machines"] == 1
    await roll()  # re-rolls the safety margin: recomputed, not added again
    end = t0 + timedelta(minutes=60)
    first = (await db_client.get(f"{API}/analytics/energy", params=params(t0, end))).json()
    assert first["totals"]["energy_kwh"] == 5.0
    # A historian replay of older data arrives later: it lands in the right buckets.
    await readings(a, t0 + timedelta(minutes=30), 15)
    assert (await roll())["machines"] == 1
    again = (await db_client.get(f"{API}/analytics/energy", params=params(t0, end))).json()
    assert again["totals"]["energy_kwh"] == 7.5
    async with get_sessionmaker()() as session:
        buckets = await session.scalar(text("SELECT count(*) FROM machine_rollups"))
    assert buckets == 3  # 45 minutes = three 15-minute buckets, no duplicates


async def test_days_follow_the_site_time_zone(db_client: AsyncClient) -> None:
    s = await setup_site(db_client, tz="Asia/Kolkata")
    (a,) = s["assets"]
    day = anchor(3).replace(hour=17, minute=30)  # 23:00 IST
    await readings(a, day, 120, power=6.0)  # until 01:00 IST the next day
    await roll()
    r = await db_client.get(
        f"{API}/analytics/energy",
        params=params(day, day + timedelta(hours=2), granularity="day"),
    )
    body = r.json()
    assert body["scope"]["timezone"] == "Asia/Kolkata"
    series = body["series"]
    assert [p["energy_kwh"] for p in series] == [6.0, 6.0]
    # The second period starts at local midnight (18:30 UTC).
    assert datetime.fromisoformat(series[1]["start"]) == day + timedelta(hours=1)


async def test_range_limits(db_client: AsyncClient) -> None:
    now = datetime.now(UTC)
    bad = [
        params(now - timedelta(days=400), now),
        params(now - timedelta(days=40), now, granularity="hour"),
        params(now, now - timedelta(days=1)),
    ]
    for p in bad:
        r = await db_client.get(f"{API}/analytics/energy", params=p)
        assert r.status_code == 422, p
    ok = await db_client.get(f"{API}/analytics/energy")
    assert ok.status_code == 200
    scope = ok.json()["scope"]
    start, end = (datetime.fromisoformat(scope[k]) for k in ("start", "end"))
    assert bucket_floor(start) == start and bucket_floor(end) == end
    assert timedelta(days=7) <= end - start <= timedelta(days=7, minutes=15)


# --- reliability --------------------------------------------------------------------------------


async def test_mtbf_and_mttr_need_enough_history(db_client: AsyncClient) -> None:
    s = await setup_site(db_client, n=2)
    a, b = s["assets"]
    t0 = anchor(3)
    await readings(a, t0, 26 * 60)  # 26 running hours
    await readings(b, t0, 26 * 60)
    async with get_sessionmaker()() as session:
        for aid, opened, repair_h in (
            (a, t0 + timedelta(hours=2), 2),
            (a, t0 + timedelta(hours=10), 4),
            (b, t0 + timedelta(hours=5), 1),
        ):
            session.add(
                Incident(
                    id=uuid.uuid4(),
                    asset_id=uuid.UUID(aid),
                    title="Trip",
                    severity=AlertSeverity.HIGH,
                    status=IncidentStatus.RESOLVED,
                    opened_at=opened,
                    resolved_at=opened + timedelta(hours=repair_h),
                )
            )
        await session.commit()
    await roll()
    r = await db_client.get(
        f"{API}/analytics/operations", params=params(t0, t0 + timedelta(hours=26))
    )
    m = by_tag(r.json()["by_machine"])
    rel_a, rel_b = m["PMP-1"]["reliability"], m["PMP-2"]["reliability"]
    assert rel_a["failures"] == 2
    assert rel_a["mtbf_hours"] == 13.0 and rel_a["mttr_hours"] == 3.0
    assert rel_b["mtbf_hours"] is None and "at least 2 failures" in rel_b["mtbf_note"]
    assert rel_b["mttr_hours"] is None
    assert m["PMP-1"]["figures"]["availability_pct"] == 100.0


async def test_operations_pagination(db_client: AsyncClient) -> None:
    await setup_site(db_client, n=3)
    r = await db_client.get(f"{API}/analytics/operations", params={"limit": 2, "offset": 2})
    body = r.json()
    assert body["machines_total"] == 3
    assert [m["tag"] for m in body["by_machine"]] == ["PMP-3"]


# --- access control -----------------------------------------------------------------------------


async def test_analytics_respects_sites_and_organizations(
    db_client: AsyncClient, as_user: Any
) -> None:
    sa = await setup_site(db_client, "SITE-A")
    sb = await setup_site(db_client, "SITE-B")
    t0 = anchor()
    for s in (sa, sb):
        await readings(s["assets"][0], t0, 30)
    await roll()
    viewer, _ = await as_user("viewer", sites=[sa["site"]])
    rng = params(t0, t0 + timedelta(hours=1))
    body = (await viewer.get(f"{API}/analytics/energy", params=rng)).json()
    assert [x["code"] for x in body["scope"]["sites"]] == ["SITE-A"]
    assert body["totals"]["energy_kwh"] == 5.0
    assert (
        await viewer.get(f"{API}/analytics/energy", params={**rng, "site_id": sb["site"]})
    ).status_code == 404
    assert (
        await viewer.get(
            f"{API}/analytics/operations", params={**rng, "machine_id": sb["assets"][0]}
        )
    ).status_code == 404
    picker = (await viewer.get(f"{API}/analytics/machines")).json()
    assert [m["site_code"] for m in picker] == ["SITE-A"]
    csv_b = await viewer.get(f"{API}/analytics/energy.csv", params={**rng, "site_id": sb["site"]})
    assert csv_b.status_code == 404
    outsider, _ = await as_user("org_admin", org="other-co")
    other = (await outsider.get(f"{API}/analytics/report", params=rng)).json()
    assert other["scope"]["machines"] == 0 and other["energy"]["totals"]["energy_kwh"] == 0
    assert (
        await outsider.get(f"{API}/analytics/insights", params={**rng, "site_id": sa["site"]})
    ).status_code == 404
    # Viewers may read but not regenerate or optimise.
    assert (await viewer.post(f"{API}/analytics/recommendations/generate")).status_code == 403
    opt = await viewer.post(f"{API}/analytics/optimization", json={"site_id": sa["site"]})
    assert opt.status_code == 403


# --- exports ------------------------------------------------------------------------------------


def parse(body: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(body)))


async def test_csv_exports_match_the_dashboard(db_client: AsyncClient) -> None:
    s = await setup_site(db_client, n=2)
    t0 = anchor()
    await readings(s["assets"][0], t0, 50, power=7.3)
    await readings(s["assets"][1], t0 + timedelta(minutes=5), 20, power=3.1)
    await roll()
    p = params(t0, t0 + timedelta(hours=2))
    energy = (await db_client.get(f"{API}/analytics/energy", params=p)).json()
    r = await db_client.get(f"{API}/analytics/energy.csv", params=p)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = parse(r.text)
    machines = {x["machine_tag"]: x for x in rows if x["level"] == "machine"}
    for m in energy["by_machine"]:
        assert float(machines[m["tag"]]["energy_kwh"]) == m["energy_kwh"]
        assert float(machines[m["tag"]]["coverage_pct"]) == m["coverage_pct"]
    total = next(x for x in rows if x["level"] == "total")
    assert float(total["energy_kwh"]) == energy["totals"]["energy_kwh"]
    periods = [float(x["energy_kwh"]) for x in rows if x["level"] == "period"]
    assert periods == [x["energy_kwh"] for x in energy["series"]]

    ops = (await db_client.get(f"{API}/analytics/operations", params=p)).json()
    ops_rows = parse((await db_client.get(f"{API}/analytics/operations.csv", params=p)).text)
    om = {x["machine_tag"]: x for x in ops_rows if x["level"] == "machine"}
    for m in ops["by_machine"]:
        assert float(om[m["tag"]]["availability_pct"]) == m["figures"]["availability_pct"]
        assert float(om[m["tag"]]["downtime_hours"]) == m["figures"]["downtime_hours"]

    report = parse((await db_client.get(f"{API}/analytics/report.csv", params=p)).text)
    kwh = {
        x["machine_tag"]: float(x["value"])
        for x in report
        if x["section"] == "energy" and x["level"] == "machine" and x["metric"] == "energy_kwh"
    }
    assert kwh == {m["tag"]: m["energy_kwh"] for m in energy["by_machine"]}


async def test_csv_neutralises_formulas(db_client: AsyncClient) -> None:
    site = await create(db_client, f"{API}/sites", code="S-1", name="Plant")
    await create(
        db_client,
        f"{API}/assets",
        site_id=site["id"],
        tag="PMP-9",
        name="=HYPERLINK(1)",
        asset_type="pump",
    )
    rows = parse((await db_client.get(f"{API}/analytics/energy.csv")).text)
    machine = next(x for x in rows if x["level"] == "machine")
    assert machine["machine_name"] == "'=HYPERLINK(1)"


# --- insights and recommendations ---------------------------------------------------------------


async def energy_scenario(c: AsyncClient) -> tuple[dict[str, Any], datetime]:
    """Baseline (10-8 days ago): power = 0.2 x load. Current (2-1 days ago): 0.26 x load,
    i.e. 30 % more energy at the same loads."""
    s = await setup_site(c)
    (a,) = s["assets"]
    now = bucket_floor(datetime.now(UTC))
    await readings(a, now - timedelta(days=10), 2 * 24 * 60, per_util=0.2)
    await readings(a, now - timedelta(days=2), 24 * 60, per_util=0.26)
    await roll()
    return s, now


async def test_energy_insight_is_load_normalised_and_explained(db_client: AsyncClient) -> None:
    _, now = await energy_scenario(db_client)
    r = await db_client.get(
        f"{API}/analytics/insights",
        params=params(now - timedelta(days=7), now),
    )
    body = r.json()
    energy = [i for i in body["insights"] if i["kind"] == "energy_above_baseline"]
    assert len(energy) == 1
    ins = energy[0]
    assert ins["evidence"]["model"] == "load-adjusted line"
    assert ins["evidence"]["excess_pct"] == pytest.approx(30.0, abs=0.5)
    assert ins["evidence"]["r2"] == pytest.approx(1.0, abs=0.01)
    assert ins["severity"] == "high"
    assert "same load" in ins["title"] and "kWh" in ins["explanation"]
    assert body["checked"]["energy_above_baseline"] == 1


async def test_recommendation_lifecycle(db_client: AsyncClient, as_user: Any) -> None:
    s, now = await energy_scenario(db_client)
    async with get_sessionmaker()() as session:
        site = await session.get_one(Site, uuid.UUID(s["site"]))
        first = await recs.generate_for_site(session, site, now=now)
        await session.commit()
        second = await recs.generate_for_site(session, site, now=now + timedelta(minutes=15))
        await session.commit()
    assert first.created >= 1 and second.created == 0 and second.updated == first.created
    page = (await db_client.get(f"{API}/analytics/recommendations")).json()
    energy = [x for x in page["items"] if x["kind"] == "energy_above_baseline"]
    assert len(energy) == 1
    rec = energy[0]
    assert rec["status"] == "new" and rec["severity"] == "high" and rec["impact"] == "high"
    assert "not a projected saving" in rec["impact_detail"]
    assert rec["priority"] == pytest.approx(3 * 3 * 1.0, abs=2.5)

    viewer, _ = await as_user("viewer", sites=[s["site"]])
    denied = await viewer.post(
        f"{API}/analytics/recommendations/{rec['id']}/status", json={"status": "accepted"}
    )
    assert denied.status_code == 403
    engineer, _ = await as_user("maintenance_engineer", sites=[s["site"]])
    accepted = await engineer.post(
        f"{API}/analytics/recommendations/{rec['id']}/status",
        json={"status": "accepted", "note": "Checking bearings", "create_work_order": True},
    )
    assert accepted.status_code == 200, accepted.text
    out = accepted.json()
    assert out["status"] == "accepted" and out["work_order"] is not None
    assert out["decided_by"] == "Maintenance Engineer"
    back = await engineer.post(
        f"{API}/analytics/recommendations/{rec['id']}/status", json={"status": "new"}
    )
    assert back.status_code == 409
    async with get_sessionmaker()() as session:
        wo = await session.get_one(WorkOrder, uuid.UUID(out["work_order"]["id"]))
        assert wo.recommendation_key == f"analytics:AR-{rec['number']}"
        wo.status = WorkOrderStatus.COMPLETED
        wo.started_at = now - timedelta(hours=1)
        wo.completed_at = now
        await session.commit()
        site = await session.get_one(Site, uuid.UUID(s["site"]))
        stats = await recs.generate_for_site(session, site, now=now + timedelta(minutes=30))
        await session.commit()
    assert stats.completed == 1
    done = (await db_client.get(f"{API}/analytics/recommendations/{rec['id']}")).json()
    assert done["status"] == "completed" and done["completed_at"] is not None
    # Completed, so the still-present condition becomes a new recommendation next run.
    async with get_sessionmaker()() as session:
        actions = list(
            await session.scalars(
                text(
                    "SELECT action FROM audit_log WHERE entity_type = 'recommendation' "
                    "AND entity_id = :id ORDER BY at"
                ),
                {"id": rec["id"]},
            )
        )
    assert actions == [
        "recommendation.created",
        "recommendation.accepted",
        "recommendation.completed",
    ]


async def test_rejected_recommendations_are_not_recreated(db_client: AsyncClient) -> None:
    s, now = await energy_scenario(db_client)
    async with get_sessionmaker()() as session:
        site = await session.get_one(Site, uuid.UUID(s["site"]))
        await recs.generate_for_site(session, site, now=now)
        await session.commit()
    items = (await db_client.get(f"{API}/analytics/recommendations")).json()["items"]
    for item in items:
        r = await db_client.post(
            f"{API}/analytics/recommendations/{item['id']}/status",
            json={"status": "rejected", "note": "Planned process change"},
        )
        assert r.status_code == 200
    async with get_sessionmaker()() as session:
        site = await session.get_one(Site, uuid.UUID(s["site"]))
        stats = await recs.generate_for_site(session, site, now=now + timedelta(hours=1))
        await session.commit()
    assert stats.created == 0
    open_ = await db_client.get(f"{API}/analytics/recommendations", params={"status": "new"})
    assert open_.json()["total"] == 0


async def test_health_trend_links_existing_alert_instead_of_duplicating(
    db_client: AsyncClient,
) -> None:
    s = await setup_site(db_client)
    (a,) = s["assets"]
    aid = uuid.UUID(a)
    now = bucket_floor(datetime.now(UTC))
    async with get_sessionmaker()() as session:
        for i in range(10):
            at = now - timedelta(days=5) + timedelta(hours=8 * i)
            session.add(
                _prediction(aid, at, degradation=0.2 + 0.03 * i, level="elevated", rul=400 - i)
            )
        session.add(
            Alert(
                id=uuid.uuid4(),
                asset_id=aid,
                rule=AlertRule.HEALTH,
                dedup_key=f"{a}:health",
                severity=AlertSeverity.WARNING,
                peak_severity=AlertSeverity.WARNING,
                status=AlertStatus.ACTIVE,
                title="PMP-1 degradation high",
                description="",
                recommended_action="",
                source_type="prediction",
                first_seen_at=now - timedelta(days=1),
                last_seen_at=now,
            )
        )
        await session.commit()
    body = (
        await db_client.get(
            f"{API}/analytics/insights", params=params(now - timedelta(days=7), now)
        )
    ).json()
    health = [i for i in body["insights"] if i["kind"] == "health_worsening"]
    assert len(health) == 1
    assert health[0]["already_alerted"] is True
    assert health[0]["related_alerts"][0]["rule"] == "health"
    assert health[0]["evidence"]["change"] == pytest.approx(0.27, abs=0.001)
    async with get_sessionmaker()() as session:
        site = await session.get_one(Site, uuid.UUID(s["site"]))
        await recs.generate_for_site(session, site, now=now)
        await session.commit()
        kinds = list(await session.scalars(select(Recommendation.kind)))
    assert "health_worsening" not in kinds  # the alert already asks for this action


def _prediction(aid: uuid.UUID, at: datetime, *, degradation: float, level: str, rul: float) -> Any:
    from app.models import MachinePrediction

    return MachinePrediction(
        id=uuid.uuid4(),
        asset_id=aid,
        created_at=at,
        window_end=at,
        model_version="test",
        degradation=degradation,
        failure_risk=0.3,
        failure_risk_level=level,
        rul_hours=rul,
        confidence="medium",
        data_completeness=1.0,
        temperature_forecast=[],
        vibration_forecast=[],
    )


async def test_status_reports_freshness(db_client: AsyncClient) -> None:
    s = await setup_site(db_client)
    await readings(s["assets"][0], anchor(), 15)
    before = (await db_client.get(f"{API}/analytics/status")).json()
    assert before["data_through"] is None and before["machines_with_data"] == 0
    await roll()
    after = (await db_client.get(f"{API}/analytics/status")).json()
    assert after["data_through"] is not None and after["machines_with_data"] == 1
    assert after["rollup_minutes"] == 15


async def test_recommendation_status_values(db_client: AsyncClient) -> None:
    assert {s.value for s in RecommendationStatus} == {"new", "accepted", "rejected", "completed"}
    assert recs.TRANSITIONS[RecommendationStatus.COMPLETED] == frozenset()
    assert recs.priority("critical", "high", "high") == 12.0
    assert recs.priority("warning", "low", "low") == 1.0


# --- optimisation comparison (reuses the milestone-6 optimiser) -----------------------------


@pytest.fixture
def twin(fresh_runtime: Any, tmp_path: Any) -> Any:
    from pathlib import Path

    fresh_runtime.twin.fleet_file = str(
        Path(__file__).resolve().parents[2] / "simulator" / "fleet.json"
    )
    fresh_runtime.predictions.model_dir = tmp_path  # no trained model: limit-proximity risk

    async def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("analytics must never send a command")

    fresh_runtime.simulator.send = forbidden
    return fresh_runtime


async def test_optimization_compares_simulated_with_measured(
    db_client: AsyncClient, twin: Any
) -> None:
    from pathlib import Path

    from industrialtwin_common.fleet import load_fleet

    from app.scripts.register_fleet import register

    await register(load_fleet(Path(twin.twin.fleet_file)))
    machines = (await db_client.get(f"{API}/machines", params={"limit": 100})).json()["items"]
    ids = {m["machine_id"]: m["id"] for m in machines}
    pump, fan = ids["PMP-101"], next(v for k, v in ids.items() if k.startswith("FAN"))
    t0 = anchor()
    await readings(pump, t0, 60, power=11.0)
    await roll()
    r = await db_client.post(
        f"{API}/analytics/optimization",
        json={
            "machine_ids": [pump, fan],
            "weights": {"energy": 2, "health": 1, "efficiency": 1, "risk": 1},
            "start": t0.isoformat(),
            "end": (t0 + timedelta(hours=1)).isoformat(),
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["simulated"] is True and body["physical_control"] == "disabled"
    assert body["weights"]["energy"] == 2.0 and body["constraints"] and body["assumptions"]
    rows = {m["machine_id"]: m for m in body["machines"]}
    p = rows[pump]
    assert p["status"] in ("ok", "infeasible")
    assert p["baseline"]["energy_kw"] > 0
    assert p["measured_avg_power_kw"] == 11.0  # measured, from telemetry
    assert rows[fan]["measured_avg_power_kw"] is None  # no telemetry: nothing invented
    if p["status"] == "ok":
        assert set(p["change_pct"]) == {
            "energy_kw",
            "health_stress",
            "energy_per_output",
            "downtime_risk",
        }
    assert body["measured_totals"]["avg_power_kw"] == 11.0


async def test_optimization_limits(db_client: AsyncClient) -> None:
    r = await db_client.post(f"{API}/analytics/optimization", json={})
    assert r.status_code == 422
    too_many = [str(uuid.uuid4()) for _ in range(13)]
    r = await db_client.post(f"{API}/analytics/optimization", json={"machine_ids": too_many})
    assert r.status_code == 422
    bad = await db_client.post(
        f"{API}/analytics/optimization",
        json={"machine_ids": [str(uuid.uuid4())]},
    )
    assert bad.status_code == 404
