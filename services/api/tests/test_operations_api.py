"""Milestone 7 against a real database: alert generation and deduplication, incidents,
work orders, notifications, audit log and the operations overview.

Machine states, predictions and anomalies are written directly (they come from milestones
2-5, which have their own tests); the alert engine is run explicitly with a chosen clock.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.db.session import get_sessionmaker
from app.models import Asset, MachineAnomaly, MachinePrediction, MachineReading, Site
from app.models.enums import MachineState
from app.models.operations import Alert, AlertRule, AlertSeverity, AlertStatus, UserRole
from app.models.telemetry import MachineStateRecord
from app.telemetry.runtime import TelemetryRuntime
from tests.conftest import add_user, create
from tests.telemetry_helpers import register_test_fleet

API = "/api/v1"


# --- helpers -------------------------------------------------------------------------------


async def fleet() -> dict[str, uuid.UUID]:
    await register_test_fleet()
    async with get_sessionmaker()() as s:
        return {tag: aid for aid, tag in await s.execute(select(Asset.id, Asset.tag))}


async def set_state(asset_id: uuid.UUID, state: MachineState, *reasons: str) -> None:
    now = datetime.now(UTC)
    values = {
        "asset_id": asset_id,
        "state": state,
        "reasons": list(reasons),
        "state_since": now,
        "last_reading_at": now,
    }
    async with get_sessionmaker()() as s:
        stmt = insert(MachineStateRecord).values(**values)
        await s.execute(
            stmt.on_conflict_do_update(
                index_elements=["asset_id"],
                set_={"state": state, "reasons": list(reasons), "state_since": now},
            )
        )
        await s.commit()


async def add_prediction(
    asset_id: uuid.UUID,
    *,
    level: str = "low",
    risk: float = 0.1,
    degradation: float = 0.1,
    rul: float | None = None,
    seconds_ago: float = 0,
) -> uuid.UUID:
    p = MachinePrediction(
        id=uuid.uuid4(),
        asset_id=asset_id,
        created_at=datetime.now(UTC) - timedelta(seconds=seconds_ago),
        window_end=datetime.now(UTC),
        model_version="test-v1",
        degradation=degradation,
        failure_risk=risk,
        failure_risk_level=level,
        rul_hours=rul,
        confidence="medium",
        data_completeness=1.0,
        temperature_forecast=[],
        vibration_forecast=[],
    )
    async with get_sessionmaker()() as s:
        s.add(p)
        await s.commit()
    return p.id


async def add_anomaly(asset_id: uuid.UUID, *, severity: str = "critical") -> uuid.UUID:
    now = datetime.now(UTC)
    a = MachineAnomaly(
        id=uuid.uuid4(),
        asset_id=asset_id,
        started_at=now,
        last_seen_at=now,
        ended_at=None,
        severity=severity,
        status="known_fault",
        category="vibration",
        alert=False,
        assessments=3,
        model_version="test-v1",
        scores={},
        contributions=[],
        residuals={},
        reasons=["vibration_mm_s above expected"],
        guard=None,
        novelty=None,
    )
    async with get_sessionmaker()() as s:
        s.add(a)
        await s.commit()
    return a.id


async def add_reading(asset_id: uuid.UUID, *, sim_health: float | None) -> None:
    async with get_sessionmaker()() as s:
        s.add(
            MachineReading(
                asset_id=asset_id,
                time=datetime.now(UTC),
                id=uuid.uuid4(),
                temperature_c=55.0,
                state=MachineState.NORMAL,
                sim_health=sim_health,
            )
        )
        await s.commit()


# Milestone-7 role names, mapped to the milestone-8 roles that replaced them.
ROLES = {
    "operator": UserRole.OPERATOR,
    "technician": UserRole.MAINTENANCE_ENGINEER,
    "engineer": UserRole.MAINTENANCE_ENGINEER,
    "manager": UserRole.SITE_MANAGER,
    "viewer": UserRole.VIEWER,
}
_TOKENS: dict[str, str] = {}


async def user(c: AsyncClient, name: str, role: str) -> str:
    """A signed-in member of every site that exists so far."""
    async with get_sessionmaker()() as s:
        sites = [str(sid) for sid in await s.scalars(select(Site.id))]
    slug = name.lower().replace(" ", ".")
    u = await add_user(ROLES[role], sites=sites, name=name, email=f"{slug}@example.com")
    _TOKENS[u.id] = u.token
    return u.id


def as_user(uid: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {_TOKENS[uid]}"}


async def alerts(c: AsyncClient, **params: Any) -> list[dict[str, Any]]:
    resp = await c.get(f"{API}/alerts", params=params)
    assert resp.status_code == 200, resp.text
    items: list[dict[str, Any]] = resp.json()["items"]
    return items


async def unread(c: AsyncClient, uid: str) -> int:
    resp = await c.get(f"{API}/notifications/unread-count", headers=as_user(uid))
    assert resp.status_code == 200
    n: int = resp.json()["unread"]
    return n


# --- alerts --------------------------------------------------------------------------------


async def test_threshold_alert_dedup_escalation_and_auto_resolve(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    c, engine = db_client, fresh_runtime.alerts
    ids = await fleet()
    operator = await user(c, "Asha Operator", "operator")
    technician = await user(c, "Ravi Tech", "technician")
    viewer = await user(c, "Vik Viewer", "viewer")
    await set_state(ids["PMP-1"], MachineState.WARNING, "vibration_mm_s 3.0 ≥ warning 2.5")

    t0 = datetime.now(UTC)
    changes = await engine.evaluate(t0)
    assert len(changes.created) == 1
    for i in range(1, 4):  # the same ongoing issue: still one alert
        await engine.evaluate(t0 + timedelta(seconds=15 * i))
    [a] = await alerts(c)
    assert (a["machine_tag"], a["rule"], a["severity"], a["status"]) == (
        "PMP-1",
        "threshold",
        "warning",
        "active",
    )
    assert a["recommended_action"] and a["description"].startswith("vibration_mm_s")
    assert a["simulated"] is False  # no simulator readings: treated as a real reading
    assert a["source_link"] == f"/machines/{ids['PMP-1']}#operations"
    assert await unread(c, operator) == 0  # warnings don't notify

    # Acknowledge, then the condition worsens: the alert needs attention again.
    resp = await c.post(f"{API}/alerts/{a['id']}/acknowledge", json={}, headers=as_user(operator))
    assert resp.status_code == 200 and resp.json()["acknowledged_by"]["name"] == "Asha Operator"
    assert (
        await c.post(f"{API}/alerts/{a['id']}/acknowledge", json={}, headers=as_user(operator))
    ).status_code == 409
    await set_state(ids["PMP-1"], MachineState.CRITICAL, "vibration_mm_s 4.1 ≥ alarm 3.8")
    await engine.evaluate(t0 + timedelta(seconds=60))
    [a] = await alerts(c)
    assert (a["severity"], a["peak_severity"], a["status"]) == ("critical", "critical", "active")
    assert await unread(c, operator) == 1  # critical escalation notifies responders
    assert await unread(c, technician) == 1  # maintenance engineers respond too (M8)
    assert await unread(c, viewer) == 0  # viewers only look

    # Condition clears: held for the clear-hold, then resolved automatically.
    await set_state(ids["PMP-1"], MachineState.NORMAL)
    await engine.evaluate(t0 + timedelta(seconds=75))
    [a] = await alerts(c)
    assert a["status"] == "active" and a["cleared_since"] is not None
    await engine.evaluate(t0 + timedelta(seconds=75 + 61))
    [a] = await alerts(c)
    assert (a["status"], a["resolution"]) == ("resolved", "condition_cleared")
    assert await alerts(c, active=True) == []

    audit = (await c.get(f"{API}/audit", params={"entity_id": a["id"]})).json()["items"]
    actions = [e["action"] for e in reversed(audit)]
    assert actions == [
        "alert.raised",
        "alert.acknowledged",
        "alert.severity_changed",
        "alert.resolved",
    ]
    assert audit[0]["actor"] is None  # the engine
    assert audit[2]["actor"]["name"] == "Asha Operator"

    # The issue comes back after resolving: a new alert, history kept.
    await set_state(ids["PMP-1"], MachineState.WARNING, "vibration_mm_s 3.0 ≥ warning 2.5")
    await engine.evaluate(t0 + timedelta(seconds=300))
    assert len(await alerts(c)) == 2 and len(await alerts(c, active=True)) == 1


async def test_database_rejects_two_open_alerts_for_one_condition(db_client: AsyncClient) -> None:
    ids = await fleet()
    now = datetime.now(UTC)

    def alert() -> Alert:
        return Alert(
            id=uuid.uuid4(),
            asset_id=ids["FAN-1"],
            rule=AlertRule.OFFLINE,
            dedup_key="offline",
            severity=AlertSeverity.HIGH,
            peak_severity=AlertSeverity.HIGH,
            status=AlertStatus.ACTIVE,
            title="x",
            description="x",
            recommended_action="x",
            source_type="machine_state",
            evidence={},
            simulated=False,
            first_seen_at=now,
            last_seen_at=now,
            occurrences=1,
        )

    first = alert()
    async with get_sessionmaker()() as s:
        s.add(first)
        await s.commit()
    with pytest.raises(IntegrityError, match="uq_alerts_open_condition"):
        async with get_sessionmaker()() as s:
            s.add(alert())
            await s.commit()
    # Once resolved, the same condition may be raised again.
    async with get_sessionmaker()() as s:
        resolved = await s.get(Alert, first.id)
        assert resolved is not None
        resolved.status = AlertStatus.RESOLVED
        await s.commit()
    async with get_sessionmaker()() as s:
        s.add(alert())
        await s.commit()


async def test_prediction_anomaly_and_offline_alerts(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    ids = await fleet()
    await set_state(ids["PMP-1"], MachineState.NORMAL)
    await set_state(ids["FAN-1"], MachineState.OFFLINE)
    await add_reading(ids["PMP-1"], sim_health=0.6)  # simulator ground truth present
    await add_prediction(ids["PMP-1"], level="high", risk=0.8, seconds_ago=120)
    pred_id = await add_prediction(ids["PMP-1"], level="high", risk=0.9, degradation=0.65)
    episode = await add_anomaly(ids["PMP-1"])
    await add_anomaly(ids["FAN-1"])  # ignored: the fan is offline

    await fresh_runtime.alerts.evaluate()
    by_rule = {a["rule"]: a for a in await alerts(c)}
    assert set(by_rule) == {"failure_risk", "health", "anomaly", "offline"}
    assert by_rule["offline"]["machine_tag"] == "FAN-1"
    assert by_rule["failure_risk"]["severity"] == "high"
    assert by_rule["failure_risk"]["source_id"] == str(pred_id)
    assert by_rule["health"]["severity"] == "high"
    assert by_rule["anomaly"]["severity"] == "critical"
    assert by_rule["anomaly"]["source_id"] == str(episode)
    assert by_rule["anomaly"]["source_link"] == f"/machines/{ids['PMP-1']}#anomalies"
    assert by_rule["health"]["source_link"] == f"/machines/{ids['PMP-1']}#predictions"
    assert all(by_rule[r]["simulated"] for r in ("failure_risk", "health", "anomaly"))

    # Filters, sorting and pagination.
    crit = await alerts(c, severity="critical")
    assert [a["rule"] for a in crit] == ["anomaly"]
    page = (await c.get(f"{API}/alerts", params={"limit": 2, "sort": "severity"})).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    assert page["items"][0]["severity"] == "critical"
    assert [a["machine_tag"] for a in await alerts(c, q="FAN")] == ["FAN-1"]
    assert (await c.get(f"{API}/alerts", params={"limit": 500})).status_code == 422
    assert (await c.get(f"{API}/alerts", params={"severity": "bogus"})).status_code == 422
    assert (await c.get(f"{API}/alerts/{uuid.uuid4()}")).status_code == 404


# --- incidents -----------------------------------------------------------------------------


async def test_incident_lifecycle_from_alert(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    ids = await fleet()
    manager = await user(c, "Meena Manager", "manager")
    engineer = await user(c, "Edwin Engineer", "engineer")
    await set_state(ids["PMP-1"], MachineState.CRITICAL, "temperature_c 82 ≥ alarm 80")
    await fresh_runtime.alerts.evaluate()
    [alert] = await alerts(c)

    resp = await c.post(
        f"{API}/alerts/{alert['id']}/incident",
        json={"assignee_id": engineer},
        headers=as_user(manager),
    )
    assert resp.status_code == 201, resp.text
    inc = resp.json()
    assert (inc["status"], inc["severity"], inc["alert_count"]) == ("open", "critical", 1)
    assert inc["number"] == 1 and inc["assignee"]["name"] == "Edwin Engineer"
    assert await unread(c, engineer) >= 1  # assignment (and the critical alert itself)
    # The alert can't be escalated twice.
    again = await c.post(f"{API}/alerts/{alert['id']}/incident", json={}, headers=as_user(manager))
    assert again.status_code == 409

    path = f"{API}/incidents/{inc['id']}"
    status = f"{path}/status"
    bad = await c.post(status, json={"status": "closed"}, headers=as_user(engineer))
    assert bad.status_code == 409 and "allowed" in bad.json()["detail"]
    for target in ("acknowledged", "investigating"):
        r = await c.post(status, json={"status": target}, headers=as_user(engineer))
        assert r.status_code == 200 and r.json()["status"] == target
    note = await c.post(
        f"{path}/notes", json={"note": "Cooling fan seized"}, headers=as_user(engineer)
    )
    assert note.status_code == 201
    no_resolution = await c.post(status, json={"status": "resolved"}, headers=as_user(engineer))
    assert no_resolution.status_code == 409
    r = await c.post(
        status,
        json={"status": "resolved", "root_cause": "Seized fan", "resolution": "Replaced fan"},
        headers=as_user(engineer),
    )
    assert r.status_code == 200
    detail = r.json()
    assert detail["resolution"] == "Replaced fan" and detail["time_to_resolve_s"] is not None
    assert detail["time_to_acknowledge_s"] is not None
    assert detail["alerts"][0]["status"] == "acknowledged"  # stops asking for attention

    # Reopen, resolve again, close; closed incidents are read-only.
    assert (await c.post(status, json={"status": "investigating"})).json()["resolved_at"] is None
    await c.post(status, json={"status": "resolved", "resolution": "Replaced fan and filter"})
    closed = await c.post(status, json={"status": "closed"}, headers=as_user(manager))
    assert closed.json()["status"] == "closed" and closed.json()["closed_at"]
    assert (await c.post(f"{path}/notes", json={"note": "late"})).status_code == 409
    assert (await c.post(f"{path}/assign", json={"assignee_id": manager})).status_code == 409
    assert (await c.patch(path, json={"title": "Renamed"})).status_code == 409

    events = (await c.get(path)).json()["events"]
    kinds = [e["kind"] for e in events]
    assert kinds[:3] == ["created", "alert_linked", "assigned"]
    assert "note" in kinds and "reopened" in kinds and kinds[-1] == "status_changed"
    assert events[0]["actor"]["name"] == "Meena Manager"

    audit = (await c.get(f"{API}/audit", params={"entity_type": "incident"})).json()["items"]
    assert {e["action"] for e in audit} >= {
        "incident.created",
        "incident.alert_linked",
        "incident.status_changed",
    }

    listed = (await c.get(f"{API}/incidents", params={"q": "INC-1"})).json()
    assert listed["total"] == 1
    assert (await c.get(f"{API}/incidents", params={"open": True})).json()["total"] == 0


async def test_incident_validation_and_assignment(db_client: AsyncClient) -> None:
    c = db_client
    ids = await fleet()
    tech = await user(c, "Tara Tech", "technician")
    other = await user(c, "Omar Tech", "technician")
    url = f"{API}/incidents"

    assert (await c.post(url, json={"title": "No machine"})).status_code == 422
    assert (await c.post(url, json={"title": "x"})).status_code == 422  # title too short
    unknown = {"title": "Unknown alert", "alert_ids": [str(uuid.uuid4())]}
    assert (await c.post(url, json=unknown)).status_code == 422
    assert (await c.post(url, json={"title": "Extra", "bogus": 1})).status_code == 422
    bad = {"Authorization": "Bearer not-a-session"}
    resp = await c.post(url, json={"title": "Bad actor"}, headers=bad)
    assert resp.status_code == 401

    inc = await create(c, url, asset_id=str(ids["FAN-1"]), title="Belt squeal", severity="warning")
    assert inc["severity"] == "warning" and inc["assignee"] is None
    assign = f"{url}/{inc['id']}/assign"
    r = await c.post(assign, json={"assignee_id": tech})
    assert r.status_code == 200 and r.json()["assignee"]["name"] == "Tara Tech"
    assert (await c.post(assign, json={"assignee_id": tech})).status_code == 409  # no change
    await c.patch(f"{API}/users/{other}", json={"active": False})
    r = await c.post(assign, json={"assignee_id": other})
    assert r.status_code == 422  # inactive users can't be assigned
    r = await c.post(assign, json={"assignee_id": None, "note": "back to the queue"})
    assert r.json()["assignee"] is None
    assert (await c.get(url, params={"unassigned": True})).json()["total"] == 1
    assert (await c.get(f"{url}/{uuid.uuid4()}")).status_code == 404

    # Assets with operational history can't be deleted.
    assert (await c.delete(f"{API}/assets/{ids['FAN-1']}")).status_code == 409


# --- work orders and maintenance ------------------------------------------------------------


async def test_maintenance_recommendation_to_completed_work_order(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    ids = await fleet()
    planner = await user(c, "Priya Planner", "manager")  # assigning others needs a manager
    tech = await user(c, "Kiran Tech", "technician")
    await set_state(ids["PMP-1"], MachineState.NORMAL)
    pred_id = await add_prediction(ids["PMP-1"], degradation=0.45)

    recs = (await c.get(f"{API}/maintenance/recommendations")).json()
    [rec] = recs
    assert (rec["kind"], rec["priority"], rec["machine_tag"]) == ("wear", "medium", "PMP-1")
    assert rec["prediction_id"] == str(pred_id)

    body = {
        "asset_id": rec["asset_id"],
        "title": rec["title"],
        "issue": rec["issue"],
        "recommended_action": rec["recommended_action"],
        "priority": rec["priority"],
        "due_at": rec["due_at"],
        "prediction_id": rec["prediction_id"],
        "recommendation_key": rec["key"],
        "assignee_id": tech,
    }
    resp = await c.post(f"{API}/work-orders", json=body, headers=as_user(planner))
    assert resp.status_code == 201, resp.text
    wo = resp.json()
    assert (wo["status"], wo["source"], wo["number"]) == ("pending", "recommendation", 1)
    assert await unread(c, tech) == 1
    # The recommendation is covered now, and can't be ordered twice.
    assert (await c.get(f"{API}/maintenance/recommendations")).json() == []
    dup = await c.post(f"{API}/work-orders", json=body)
    assert dup.status_code == 409 and "WO-1" in dup.json()["detail"]

    status = f"{API}/work-orders/{wo['id']}/status"
    assert (await c.post(status, json={"status": "scheduled"})).status_code == 409
    when = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    r = await c.post(status, json={"status": "scheduled", "scheduled_for": when})
    assert r.status_code == 200 and r.json()["scheduled_for"]
    assert (
        await c.post(status, json={"status": "completed", "completion_notes": "x"})
    ).status_code == 409
    r = await c.post(status, json={"status": "in_progress"}, headers=as_user(tech))
    assert r.json()["started_at"]
    assert (await c.post(status, json={"status": "completed"})).status_code == 409
    r = await c.post(
        status,
        json={"status": "completed", "completion_notes": "Replaced impeller bearing"},
        headers=as_user(tech),
    )
    done = r.json()
    assert done["status"] == "completed" and done["completed_at"]
    assert [e["kind"] for e in done["events"]] == [
        "created",
        "assigned",
        "status_changed",
        "status_changed",
        "status_changed",
    ]
    assert (
        await c.patch(f"{API}/work-orders/{wo['id']}", json={"title": "Too late"})
    ).status_code == 409
    assert (await c.post(status, json={"status": "pending"})).status_code == 409

    # Maintenance history and the machine timeline.
    history = (
        await c.get(f"{API}/work-orders", params={"machine_id": str(ids["PMP-1"]), "open": False})
    ).json()
    assert history["total"] == 1
    timeline = (await c.get(f"{API}/operations/machines/{ids['PMP-1']}/timeline")).json()
    kinds = [t["kind"] for t in timeline["items"]]
    assert kinds.count("work_order_status") == 3 and "work_order_created" in kinds
    assert timeline["items"][0]["kind"] == "work_order_status"  # newest first
    # The recommendation comes back once the work order is done (wear still predicted).
    assert len((await c.get(f"{API}/maintenance/recommendations")).json()) == 1


async def test_work_order_validation_and_due_reminders(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    ids = await fleet()
    tech = await user(c, "Lena Tech", "technician")
    base = {
        "asset_id": str(ids["FAN-1"]),
        "title": "Replace belt",
        "issue": "Belt worn",
        "recommended_action": "Replace the drive belt",
    }
    url = f"{API}/work-orders"
    assert (await c.post(url, json={**base, "asset_id": str(uuid.uuid4())})).status_code == 422
    assert (await c.post(url, json={**base, "priority": "whenever"})).status_code == 422
    assert (await c.post(url, json={**base, "issue": ""})).status_code == 422
    other_machine_incident = await create(
        c, f"{API}/incidents", asset_id=str(ids["PMP-1"]), title="Pump issue"
    )
    r = await c.post(url, json={**base, "incident_id": other_machine_incident["id"]})
    assert r.status_code == 422

    # Due soon and unassigned: every active technician is reminded once.
    soon = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    wo = await create(c, url, **base, due_at=soon, priority="high")
    later = await create(
        c,
        url,
        **{**base, "title": "Lubricate"},
        due_at=(datetime.now(UTC) + timedelta(days=5)).isoformat(),
    )
    await fresh_runtime.alerts.evaluate()
    await fresh_runtime.alerts.evaluate()
    notes = (await c.get(f"{API}/notifications", headers=as_user(tech))).json()["items"]
    assert [n["kind"] for n in notes] == ["maintenance_due"]
    assert notes[0]["entity_id"] == wo["id"] and notes[0]["link"] == f"/maintenance/{wo['id']}"

    # Moving the due date re-arms the reminder.
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    r = await c.patch(f"{url}/{later['id']}", json={"due_at": past})
    assert r.status_code == 200
    await fresh_runtime.alerts.evaluate()
    assert await unread(c, tech) == 2
    overdue = (await c.get(url, params={"overdue": True})).json()
    assert [w["number"] for w in overdue["items"]] == [later["number"]]
    assert overdue["items"][0]["overdue"] is True
    sorted_ = (await c.get(url, params={"sort": "priority", "order": "desc"})).json()["items"]
    assert sorted_[0]["priority"] == "high"
    assert (await c.get(url, params={"q": f"WO-{wo['number']}"})).json()["total"] == 1


# --- notifications, users, overview --------------------------------------------------------


async def test_notification_centre(db_client: AsyncClient) -> None:
    c = db_client
    ids = await fleet()
    alice = await user(c, "Alice Ops", "operator")
    bob = await user(c, "Bob Ops", "operator")
    # A high-severity incident notifies every responder except the person who opened it.
    r = await c.post(
        f"{API}/incidents",
        json={"asset_id": str(ids["PMP-1"]), "title": "Seal leak", "severity": "high"},
        headers=as_user(alice),
    )
    assert r.status_code == 201
    assert await unread(c, alice) == 0
    assert await unread(c, bob) == 1

    # The signed-in admin (not a responder) has an empty inbox of their own.
    assert (await c.get(f"{API}/notifications")).json()["items"] == []
    assert (await c.get(f"{API}/notifications/unread-count")).json() == {
        "unread": 0,
        "channels": ["in_app"],
    }
    [note] = (await c.get(f"{API}/notifications", headers=as_user(bob))).json()["items"]
    assert note["kind"] == "incident_opened" and note["read_at"] is None
    # Someone else's notification is indistinguishable from a missing one (M8).
    hidden = await c.post(f"{API}/notifications/{note['id']}/read", headers=as_user(alice))
    assert hidden.status_code == 404
    r = await c.post(f"{API}/notifications/{note['id']}/read", headers=as_user(bob))
    assert r.status_code == 200 and r.json()["read_at"]
    assert await unread(c, bob) == 0
    assert (
        await c.get(f"{API}/notifications", params={"unread_only": True}, headers=as_user(bob))
    ).json()["total"] == 0
    r = await c.post(f"{API}/notifications/read-all", headers=as_user(bob))
    assert r.json()["unread"] == 0
    missing = await c.post(f"{API}/notifications/{uuid.uuid4()}/read", headers=as_user(bob))
    assert missing.status_code == 404


async def test_users_directory(db_client: AsyncClient) -> None:
    """Milestone 8 replaced direct user creation with invitations (see test_access.py);
    the directory, role changes and their audit trail still work as before."""
    c = db_client
    await fleet()
    uid = await user(c, "Dev Engineer", "engineer")
    r = await c.patch(f"{API}/users/{uid}", json={"role": "site_manager"})
    assert r.status_code == 200 and r.json()["role"] == "site_manager"
    assert (await c.patch(f"{API}/users/{uid}", json={"name": None})).status_code == 422
    assert (await c.patch(f"{API}/users/{uid}", json={"role": "manager"})).status_code == 422
    assert (await c.get(f"{API}/users", params={"role": "site_manager"})).json()["total"] == 1
    audit = (await c.get(f"{API}/audit", params={"entity_type": "user"})).json()["items"]
    changed = [a for a in audit if a["action"] == "user.role_changed"]
    assert changed[0]["changes"]["role"] == ["maintenance_engineer", "site_manager"]


async def test_operations_summary_and_machine_history(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    c = db_client
    ids = await fleet()
    empty = (await c.get(f"{API}/operations/summary")).json()
    assert empty["active_alerts_total"] == 0 and empty["engine_last_run_at"] is None

    await set_state(ids["PMP-1"], MachineState.CRITICAL, "rpm 3300 ≥ alarm 3270")
    await set_state(ids["FAN-1"], MachineState.DEGRADED, "current_a 30 approaching 31")
    await add_reading(ids["PMP-1"], sim_health=0.9)
    await add_reading(ids["FAN-1"], sim_health=0.9)
    await fresh_runtime.alerts.evaluate()
    [crit] = await alerts(c, severity="critical")
    await c.post(f"{API}/alerts/{crit['id']}/incident", json={})
    await create(
        c,
        f"{API}/work-orders",
        asset_id=str(ids["PMP-1"]),
        title="Check VFD",
        issue="Overspeed",
        recommended_action="Check the VFD setpoint",
        due_at=(datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    )

    s = (await c.get(f"{API}/operations/summary")).json()
    assert s["active_alerts"] == {"info": 1, "warning": 0, "high": 0, "critical": 1}
    assert s["active_alerts_total"] == 2 and s["unacknowledged_alerts"] == 2
    assert s["open_incidents"]["open"] == 1 and s["open_incidents_total"] == 1
    assert s["unresolved_critical"] == 2  # the critical alert and its critical incident
    assert s["work_orders"]["pending"] == 1 and s["overdue_work_orders"] == 1
    assert s["engine_last_run_at"] is not None
    assert s["simulated"] is True

    rows = (
        await c.get(f"{API}/operations/machines", params={"sort": "severity", "order": "desc"})
    ).json()
    assert rows["total"] == 2
    top = rows["items"][0]
    assert (top["machine_tag"], top["worst_active_severity"]) == ("PMP-1", "critical")
    assert (top["incidents_open"], top["work_orders_open"]) == (1, 1)
    only = (await c.get(f"{API}/operations/machines", params={"q": "FAN"})).json()
    assert [m["machine_tag"] for m in only["items"]] == ["FAN-1"]
    missing = await c.get(f"{API}/operations/machines/{uuid.uuid4()}/timeline")
    assert missing.status_code == 404
