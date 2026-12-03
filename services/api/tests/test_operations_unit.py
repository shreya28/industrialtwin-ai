"""Unit tests for milestone 7's pure logic: alert rules, alert reconciliation (dedup,
escalation, auto-resolve), lifecycles, maintenance recommendations and channels."""

import itertools
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models.enums import MachineState
from app.models.operations import (
    Alert,
    AlertRule,
    AlertSeverity,
    AlertStatus,
    IncidentStatus,
    WorkOrderPriority,
    WorkOrderStatus,
)
from app.operations.engine import reconcile
from app.operations.lifecycle import (
    TransitionError,
    check_incident_transition,
    check_work_order_transition,
)
from app.operations.notify import build_channels
from app.operations.recommend import recommendations_for
from app.operations.rules import (
    AnomalyFacts,
    MachineFacts,
    PredictionFacts,
    conditions_for,
    failure_risk_condition,
    health_condition,
    threshold_condition,
)
from app.telemetry.hub import Hub

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
HOLD = timedelta(seconds=60)


def machine(state: MachineState | None = MachineState.NORMAL, *reasons: str) -> MachineFacts:
    return MachineFacts(
        asset_id=uuid.UUID(int=1),
        tag="PMP-1",
        name="Pump 1",
        state=state,
        reasons=reasons,
        simulated=True,
        machine_type="pump",
    )


def pred(
    level: str = "low", *, risk: float = 0.1, degradation: float = 0.1, rul: float | None = None
) -> PredictionFacts:
    return PredictionFacts(
        id=uuid.uuid4(),
        model_version="v1",
        failure_risk=risk,
        failure_risk_level=level,
        degradation=degradation,
        rul_hours=rul,
        confidence="medium",
    )


def anomaly(
    severity: str = "warning", status: str = "known_fault", *, alert: bool = False
) -> AnomalyFacts:
    return AnomalyFacts(
        id=uuid.uuid4(), severity=severity, status=status, category="vibration", alert=alert
    )


def severities(a: Alert) -> tuple[AlertSeverity, AlertSeverity]:
    """Read through a call so mypy doesn't keep an earlier assertion's narrowing."""
    return a.severity, a.peak_severity


def status_of(a: Alert) -> AlertStatus:
    return a.status


# --- rules ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "severity"),
    [
        (MachineState.DEGRADED, AlertSeverity.INFO),
        (MachineState.WARNING, AlertSeverity.WARNING),
        (MachineState.CRITICAL, AlertSeverity.CRITICAL),
    ],
)
def test_threshold_severity_follows_machine_state(
    state: MachineState, severity: AlertSeverity
) -> None:
    c = threshold_condition(machine(state, "vibration_mm_s 7.2 ≥ warning 7.1"))
    assert c is not None
    assert (c.rule, c.severity, c.dedup_key) == (AlertRule.THRESHOLD, severity, "limits")
    assert "bearings" in c.recommended_action  # vibration-specific action
    assert c.simulated


def test_normal_machine_raises_nothing() -> None:
    assert conditions_for(machine(), [pred(), pred()], []) == []


def test_offline_machine_only_raises_offline() -> None:
    cs = conditions_for(
        machine(MachineState.OFFLINE), [pred("high"), pred("high")], [anomaly("critical")]
    )
    assert [(c.rule, c.severity) for c in cs] == [(AlertRule.OFFLINE, AlertSeverity.HIGH)]


def test_missing_sensor_data_recommends_checking_the_sensor() -> None:
    c = threshold_condition(machine(MachineState.WARNING, "pressure_bar: no data from sensor"))
    assert c is not None and "sensor" in c.recommended_action


def test_failure_risk_needs_two_sustained_predictions() -> None:
    m = machine()
    assert failure_risk_condition(m, [pred("high")]) is None  # one spike is not enough
    assert failure_risk_condition(m, [pred("high"), pred("low")]) is None
    elevated = failure_risk_condition(m, [pred("high"), pred("elevated")])
    assert elevated is not None and elevated.severity == AlertSeverity.WARNING
    high = failure_risk_condition(m, [pred("high"), pred("high")])
    assert high is not None and high.severity == AlertSeverity.HIGH
    assert "not a probability" in high.description


@pytest.mark.parametrize(
    ("degradation", "rul", "severity"),
    [
        (0.2, None, None),
        (0.45, None, AlertSeverity.WARNING),
        (0.65, None, AlertSeverity.HIGH),
        (0.2, 60.0, AlertSeverity.HIGH),
        (0.45, 20.0, AlertSeverity.CRITICAL),
    ],
)
def test_health_condition(degradation: float, rul: float | None, severity: AlertSeverity) -> None:
    c = health_condition(machine(), pred(degradation=degradation, rul=rul))
    assert (c.severity if c else None) == severity


def test_anomaly_one_condition_per_episode_and_investigation_raises_severity() -> None:
    a, b = anomaly(), anomaly(alert=True)
    cs = conditions_for(machine(), [], [a, b])
    assert [c.dedup_key for c in cs] == [str(a.id), str(b.id)]
    assert [c.severity for c in cs] == [AlertSeverity.WARNING, AlertSeverity.HIGH]
    assert cs[0].source_type == "anomaly" and cs[0].source_id == a.id


# --- reconcile -----------------------------------------------------------------------------


def test_reconcile_creates_once_then_updates_without_duplicates() -> None:
    m = machine(MachineState.WARNING, "temperature_c 72 ≥ warning 70")
    first = reconcile(conditions_for(m, [], []), [], NOW, HOLD)
    assert len(first.created) == 1
    alert = first.created[0]
    again = reconcile(conditions_for(m, [], []), [alert], NOW + timedelta(seconds=15), HOLD)
    assert again.created == [] and again.updated == [alert]
    assert alert.last_seen_at == NOW + timedelta(seconds=15)


def test_duplicate_condition_in_one_pass_is_kept_once() -> None:
    c = threshold_condition(machine(MachineState.WARNING, "rpm 3100 ≥ warning 3080"))
    assert c is not None
    assert len(reconcile([c, c], [], NOW, HOLD).created) == 1


def test_escalation_reactivates_an_acknowledged_alert_and_tracks_peak() -> None:
    warn = machine(MachineState.WARNING, "vibration_mm_s 3 ≥ warning 2.5")
    alert = reconcile(conditions_for(warn, [], []), [], NOW, HOLD).created[0]
    alert.status = AlertStatus.ACKNOWLEDGED
    crit = machine(MachineState.CRITICAL, "vibration_mm_s 4 ≥ alarm 3.8")
    ch = reconcile(conditions_for(crit, [], []), [alert], NOW + timedelta(seconds=15), HOLD)
    assert ch.severity_changed == [(alert, AlertSeverity.WARNING)]
    assert alert.status == AlertStatus.ACTIVE
    assert alert.severity == alert.peak_severity == AlertSeverity.CRITICAL
    # Back down: severity follows, peak and acknowledgement-free status stay.
    reconcile(conditions_for(warn, [], []), [alert], NOW + timedelta(seconds=30), HOLD)
    assert severities(alert) == (AlertSeverity.WARNING, AlertSeverity.CRITICAL)


def test_clear_hold_then_auto_resolve() -> None:
    m = machine(MachineState.WARNING, "current_a 32 ≥ warning 31")
    alert = reconcile(conditions_for(m, [], []), [], NOW, HOLD).created[0]
    t1 = NOW + timedelta(seconds=15)
    ch = reconcile([], [alert], t1, HOLD)
    assert ch.clearing == [alert] and alert.cleared_since == t1
    assert alert.status == AlertStatus.ACTIVE
    ch = reconcile([], [alert], t1 + timedelta(seconds=30), HOLD)
    assert ch.resolved == []  # still within the hold
    ch = reconcile([], [alert], t1 + HOLD, HOLD)
    assert ch.resolved == [alert]
    assert status_of(alert) == AlertStatus.RESOLVED
    assert alert.resolution == "condition_cleared"


def test_condition_returning_within_hold_is_the_same_alert() -> None:
    m = machine(MachineState.WARNING, "current_a 32 ≥ warning 31")
    alert = reconcile(conditions_for(m, [], []), [], NOW, HOLD).created[0]
    reconcile([], [alert], NOW + timedelta(seconds=15), HOLD)
    ch = reconcile(conditions_for(m, [], []), [alert], NOW + timedelta(seconds=30), HOLD)
    assert ch.created == []
    assert alert.cleared_since is None and alert.occurrences == 2


# --- lifecycle -----------------------------------------------------------------------------


def test_incident_lifecycle_happy_path() -> None:
    path = [
        IncidentStatus.OPEN,
        IncidentStatus.ACKNOWLEDGED,
        IncidentStatus.INVESTIGATING,
        IncidentStatus.RESOLVED,
        IncidentStatus.CLOSED,
    ]
    for cur, nxt in itertools.pairwise(path):
        check_incident_transition(cur, nxt, resolution="replaced bearing")


@pytest.mark.parametrize(
    ("cur", "nxt"),
    [
        (IncidentStatus.OPEN, IncidentStatus.CLOSED),
        (IncidentStatus.INVESTIGATING, IncidentStatus.ACKNOWLEDGED),
        (IncidentStatus.CLOSED, IncidentStatus.INVESTIGATING),
        (IncidentStatus.OPEN, IncidentStatus.OPEN),
    ],
)
def test_incident_invalid_transitions(cur: IncidentStatus, nxt: IncidentStatus) -> None:
    with pytest.raises(TransitionError):
        check_incident_transition(cur, nxt, resolution="x")


def test_resolving_requires_resolution() -> None:
    with pytest.raises(TransitionError, match="resolution"):
        check_incident_transition(IncidentStatus.OPEN, IncidentStatus.RESOLVED, resolution="  ")


def test_work_order_transitions() -> None:
    check_work_order_transition(
        WorkOrderStatus.PENDING, WorkOrderStatus.SCHEDULED, scheduled=True, completion_notes=None
    )
    with pytest.raises(TransitionError, match="scheduled_for"):
        check_work_order_transition(
            WorkOrderStatus.PENDING,
            WorkOrderStatus.SCHEDULED,
            scheduled=False,
            completion_notes=None,
        )
    with pytest.raises(TransitionError, match="completion_notes"):
        check_work_order_transition(
            WorkOrderStatus.IN_PROGRESS,
            WorkOrderStatus.COMPLETED,
            scheduled=False,
            completion_notes=None,
        )
    with pytest.raises(TransitionError, match="cannot move"):
        check_work_order_transition(
            WorkOrderStatus.PENDING,
            WorkOrderStatus.COMPLETED,
            scheduled=False,
            completion_notes="x",
        )
    with pytest.raises(TransitionError, match="cannot move"):
        check_work_order_transition(
            WorkOrderStatus.COMPLETED,
            WorkOrderStatus.PENDING,
            scheduled=False,
            completion_notes=None,
        )


# --- recommendations -----------------------------------------------------------------------


def test_wear_recommendation_priority_and_due_date() -> None:
    [r] = recommendations_for(machine(), [pred(degradation=0.3, rul=20)], [], NOW)
    assert (r.kind, r.priority, r.key) == ("wear", WorkOrderPriority.URGENT, "PMP-1:wear")
    assert NOW < r.due_at <= NOW + timedelta(hours=20)
    [r] = recommendations_for(machine(), [pred(degradation=0.45)], [], NOW)
    assert r.priority == WorkOrderPriority.MEDIUM and r.due_at == NOW + timedelta(days=7)


def test_risk_and_anomaly_recommendations() -> None:
    known, unseen = anomaly("critical"), anomaly(status="unseen_pattern")
    recs = recommendations_for(machine(), [pred("high"), pred("high")], [known, unseen], NOW)
    assert [r.kind for r in recs] == ["failure_risk", "anomaly"]  # only known faults
    assert recs[1].key == f"PMP-1:anomaly:{known.id}"
    assert recs[1].priority == WorkOrderPriority.HIGH


def test_healthy_machine_needs_no_maintenance() -> None:
    assert recommendations_for(machine(), [pred(), pred()], [], NOW) == []


# --- channels ------------------------------------------------------------------------------


def test_only_in_app_channel_exists() -> None:
    assert len(build_channels(["in_app"], Hub())) == 1
    with pytest.raises(ValueError, match="email"):
        build_channels(["in_app", "email"], Hub())


def test_status_label() -> None:
    from app.models.operations import WorkOrderStatus
    from app.operations.lifecycle import status_label

    assert status_label(WorkOrderStatus.IN_PROGRESS) == "In progress"
    assert status_label("open") == "Open"
    assert status_label(None) == "—"
