"""Predictive maintenance recommendations from the existing models (milestones 4-5).

Pure: inputs are the facts the alert engine already loads. A recommendation has a stable
``key`` (machine + kind) so that, once a work order is created from it, it is not
recommended again while that work order is open.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.models.operations import WorkOrderPriority
from app.operations.rules import (
    DEGRADATION_HIGH,
    DEGRADATION_WARNING,
    RUL_CRITICAL_H,
    RUL_HIGH_H,
    AnomalyFacts,
    MachineFacts,
    PredictionFacts,
)

# What to do for a worn machine, by machine type (generic good practice, not OEM advice).
WEAR_ACTIONS: dict[str, str] = {
    "pump": "Inspect impeller, mechanical seals and bearings; check alignment and coupling.",
    "motor": "Inspect bearings and cooling; test winding insulation; check alignment.",
    "compressor": "Inspect valves, bearings and cooling; check oil level and condition.",
    "fan": "Inspect bearings and blades; check balance, belt tension and mounting.",
    "gearbox": "Check oil level and condition; inspect gear teeth, bearings and seals.",
}
ANOMALY_ACTIONS: dict[str, str] = {
    "vibration": "Vibration analysis; inspect bearings, alignment, coupling and mounting.",
    "thermal": "Check cooling, lubrication and ventilation; inspect for friction sources.",
    "pressure": "Inspect for leaks, blocked filters and valve faults.",
    "power": "Check the electrical supply, motor and drive; verify the mechanical load.",
    "mechanical_electrical": "Inspect bearings and alignment and test the motor's supply.",
    "data_quality": "Inspect and recalibrate the sensors; check wiring and connectors.",
}


@dataclass(frozen=True)
class Recommendation:
    key: str
    asset_id: uuid.UUID
    machine_tag: str
    kind: str  # wear | failure_risk | anomaly
    title: str
    issue: str
    recommended_action: str
    priority: WorkOrderPriority
    due_at: datetime
    prediction_id: uuid.UUID | None
    evidence: dict[str, Any] = field(default_factory=dict)
    simulated: bool = True


def _wear(m: MachineFacts, p: PredictionFacts, now: datetime) -> Recommendation | None:
    rul = p.rul_hours
    if rul is not None and rul <= RUL_CRITICAL_H:
        priority, due = WorkOrderPriority.URGENT, timedelta(hours=max(2.0, rul / 2))
    elif rul is not None and rul <= RUL_HIGH_H:
        priority, due = WorkOrderPriority.HIGH, timedelta(hours=rul / 2)
    elif p.degradation >= DEGRADATION_HIGH:
        priority, due = WorkOrderPriority.HIGH, timedelta(days=3)
    elif p.degradation >= DEGRADATION_WARNING:
        priority, due = WorkOrderPriority.MEDIUM, timedelta(days=7)
    else:
        return None
    life = f", estimated remaining life {rul:.0f} h" if rul is not None else ""
    return Recommendation(
        key=f"{m.tag}:wear",
        asset_id=m.asset_id,
        machine_tag=m.tag,
        kind="wear",
        title=f"Planned maintenance: {m.tag} wear",
        issue=(
            f"Estimated health {100 * (1 - p.degradation):.0f} %{life} "
            f"(model {p.model_version}, confidence {p.confidence})."
        ),
        recommended_action=WEAR_ACTIONS.get(m.machine_type, "Inspect the machine's wear parts."),
        priority=priority,
        due_at=now + due,
        prediction_id=p.id,
        evidence={"degradation": p.degradation, "rul_hours": p.rul_hours},
        simulated=m.simulated,
    )


def _risk(m: MachineFacts, recent: list[PredictionFacts], now: datetime) -> Recommendation | None:
    if len(recent) < 2 or {p.failure_risk_level for p in recent[:2]} != {"high"}:
        return None
    p = recent[0]
    return Recommendation(
        key=f"{m.tag}:failure_risk",
        asset_id=m.asset_id,
        machine_tag=m.tag,
        kind="failure_risk",
        title=f"Inspection: {m.tag} sustained high failure risk",
        issue=(
            f"Failure-risk score high on the last two predictions ({recent[1].failure_risk:.2f}, "
            f"{p.failure_risk:.2f}; model {p.model_version}). A ranking score, not a probability."
        ),
        recommended_action=(
            "Inspect the machine and review its sensor trends; replace worn parts found."
        ),
        priority=WorkOrderPriority.HIGH,
        due_at=now + timedelta(hours=24),
        prediction_id=p.id,
        evidence={"failure_risk": [x.failure_risk for x in recent[:2]]},
        simulated=m.simulated,
    )


def _anomaly(m: MachineFacts, a: AnomalyFacts, now: datetime) -> Recommendation | None:
    # Only recognised fault patterns; unseen/uncertain ones need investigation first.
    if a.status != "known_fault":
        return None
    critical = a.severity == "critical"
    return Recommendation(
        key=f"{m.tag}:anomaly:{a.id}",
        asset_id=m.asset_id,
        machine_tag=m.tag,
        kind="anomaly",
        title=f"Corrective maintenance: {m.tag} {a.category.replace('_', ' ')} fault",
        issue=(
            f"Anomaly detection recognised a {a.category.replace('_', ' ')} fault pattern "
            f"({a.severity})." + (f" {'; '.join(a.reasons)}." if a.reasons else "")
        ),
        recommended_action=ANOMALY_ACTIONS.get(a.category, "Inspect the machine."),
        priority=WorkOrderPriority.HIGH if critical else WorkOrderPriority.MEDIUM,
        due_at=now + timedelta(hours=24 if critical else 72),
        prediction_id=None,
        evidence={"anomaly_id": str(a.id), "category": a.category, "severity": a.severity},
        simulated=m.simulated,
    )


def recommendations_for(
    m: MachineFacts,
    predictions: list[PredictionFacts],
    anomalies: list[AnomalyFacts],
    now: datetime,
) -> list[Recommendation]:
    out: list[Recommendation] = []
    if predictions and (r := _wear(m, predictions[0], now)) is not None:
        out.append(r)
    if (r := _risk(m, predictions, now)) is not None:
        out.append(r)
    out += [r for a in anomalies if (r := _anomaly(m, a, now)) is not None]
    return out


PRIORITY_ORDER = {p: i for i, p in enumerate(reversed(list(WorkOrderPriority)))}
