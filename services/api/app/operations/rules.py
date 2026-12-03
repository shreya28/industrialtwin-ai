"""Alert rules: turn what the platform already knows about a machine into *conditions*.

Pure functions (no database), so every rule is unit-tested directly. Inputs come from
milestones 2-5: the machine state (sensor limits), the latest predictions (failure risk,
degradation, remaining useful life) and open anomaly episodes.

A condition is identified by ``(asset_id, rule, dedup_key)``. The engine keeps at most one
unresolved alert per condition, which is what prevents duplicate alerts.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from app.models.enums import MachineState
from app.models.operations import AlertRule, AlertSeverity

# Model thresholds. Degradation is the models' wear estimate (0 = new, 1 = failed).
DEGRADATION_WARNING = 0.4
DEGRADATION_HIGH = 0.6
RUL_CRITICAL_H = 24.0
RUL_HIGH_H = 72.0

_MODEL_NOTE = (
    "Model output from models trained on simulated run-to-failure data; not validated on "
    "real equipment."
)

# Recommended first action per sensor (the metric names used in machine-state reasons).
_METRIC_ACTIONS: dict[str, str] = {
    "temperature_c": (
        "Check cooling, lubrication and load; reduce load if temperature keeps rising."
    ),
    "vibration_mm_s": (
        "Inspect bearings, alignment, coupling and mounting; plan a vibration analysis."
    ),
    "pressure_bar": "Check for leaks, blocked filters or a stuck valve; verify process demand.",
    "current_a": "Check supply voltage, motor windings and mechanical load.",
    "power_kw": "Check mechanical load and drive settings; compare with the expected power.",
    "rpm": "Check the drive (VFD) setpoint, belt or coupling slip and the speed sensor.",
    "utilization_pct": "Check process demand and the machine's operating schedule.",
}
_CATEGORY_ACTIONS: dict[str, str] = {
    "vibration": _METRIC_ACTIONS["vibration_mm_s"],
    "thermal": _METRIC_ACTIONS["temperature_c"],
    "pressure": _METRIC_ACTIONS["pressure_bar"],
    "power": "Check electrical supply, motor and mechanical load.",
    "mechanical_electrical": (
        "Inspect bearings and alignment and check the motor's electrical supply: vibration "
        "and current/power changed together."
    ),
    "data_quality": "Check the sensors and their connections before acting on the readings.",
}


@dataclass(frozen=True)
class Condition:
    asset_id: uuid.UUID
    rule: AlertRule
    dedup_key: str
    severity: AlertSeverity
    title: str
    description: str
    recommended_action: str
    source_type: str
    source_id: uuid.UUID | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    simulated: bool = True

    @property
    def key(self) -> tuple[uuid.UUID, str, str]:
        return (self.asset_id, self.rule.value, self.dedup_key)


@dataclass(frozen=True)
class MachineFacts:
    """What the engine knows about one machine at evaluation time."""

    asset_id: uuid.UUID
    tag: str
    name: str
    state: MachineState | None
    reasons: tuple[str, ...] = ()
    simulated: bool = True
    machine_type: str = ""


@dataclass(frozen=True)
class PredictionFacts:
    id: uuid.UUID
    model_version: str
    failure_risk: float
    failure_risk_level: str  # low | elevated | high
    degradation: float
    rul_hours: float | None
    confidence: str


@dataclass(frozen=True)
class AnomalyFacts:
    id: uuid.UUID
    severity: str  # warning | critical (peak)
    status: str  # known_fault | unseen_pattern | uncertain | ...
    category: str
    alert: bool  # investigation alert raised
    reasons: tuple[str, ...] = ()


def _metric(reason: str) -> str | None:
    head = reason.split(" ", 1)[0].rstrip(":")
    return head if head in _METRIC_ACTIONS else None


def threshold_condition(m: MachineFacts) -> Condition | None:
    """Sensor limits, via the machine state that ingestion already evaluates."""
    if m.state == MachineState.OFFLINE:
        return Condition(
            asset_id=m.asset_id,
            rule=AlertRule.OFFLINE,
            dedup_key="offline",
            severity=AlertSeverity.HIGH,
            title=f"{m.tag} is offline",
            description=f"No telemetry from {m.name} ({m.tag}).",
            recommended_action=(
                "Check power and network to the machine's sensors and gateway; confirm "
                "whether the machine was stopped on purpose."
            ),
            source_type="machine_state",
            simulated=m.simulated,
        )
    severity = (
        {
            MachineState.DEGRADED: AlertSeverity.INFO,
            MachineState.WARNING: AlertSeverity.WARNING,
            MachineState.CRITICAL: AlertSeverity.CRITICAL,
        }.get(m.state)
        if m.state
        else None
    )
    if severity is None:
        return None
    worst = m.reasons[0] if m.reasons else str(m.state)
    metric = _metric(worst)
    if worst.endswith("no data from sensor"):
        action = "Check the sensor and its wiring; readings for this metric are missing."
    else:
        action = _METRIC_ACTIONS.get(metric or "", "Check the machine against its limits.")
    label = {
        AlertSeverity.INFO: "approaching a warning limit",
        AlertSeverity.WARNING: "past a warning limit",
        AlertSeverity.CRITICAL: "past an alarm limit",
    }[severity]
    return Condition(
        asset_id=m.asset_id,
        rule=AlertRule.THRESHOLD,
        dedup_key="limits",
        severity=severity,
        title=f"{m.tag} {label}",
        description="; ".join(m.reasons) or worst,
        recommended_action=action,
        source_type="machine_state",
        evidence={"state": str(m.state), "reasons": list(m.reasons)},
        simulated=m.simulated,
    )


def failure_risk_condition(m: MachineFacts, recent: list[PredictionFacts]) -> Condition | None:
    """Failure risk sustained over the two latest predictions (newest first).

    One high score alone is not enough: the risk model's output moves between predictions,
    so a single spike would raise and clear alerts on noise.
    """
    if len(recent) < 2:
        return None
    levels = {p.failure_risk_level for p in recent[:2]}
    if levels == {"high"}:
        severity = AlertSeverity.HIGH
    elif levels <= {"high", "elevated"}:
        severity = AlertSeverity.WARNING
    else:
        return None
    latest = recent[0]
    return Condition(
        asset_id=m.asset_id,
        rule=AlertRule.FAILURE_RISK,
        dedup_key="risk",
        severity=severity,
        title=f"{m.tag} failure risk {'high' if severity == AlertSeverity.HIGH else 'elevated'}",
        description=(
            f"Failure-risk score {recent[1].failure_risk:.2f} then {latest.failure_risk:.2f} "
            f"over the last two predictions (model {latest.model_version}, confidence "
            f"{latest.confidence}). The score ranks risk; it is not a probability. {_MODEL_NOTE}"
        ),
        recommended_action=(
            "Plan an inspection within 24 h, review the sensor trends and contributions on "
            "the machine page, and create a work order if the trend continues."
        ),
        source_type="prediction",
        source_id=latest.id,
        evidence={
            "failure_risk": [p.failure_risk for p in recent[:2]],
            "levels": [p.failure_risk_level for p in recent[:2]],
            "model_version": latest.model_version,
        },
        simulated=m.simulated,
    )


def health_condition(m: MachineFacts, p: PredictionFacts | None) -> Condition | None:
    """Wear (degradation) and remaining useful life from the latest prediction."""
    if p is None:
        return None
    severity: AlertSeverity | None = None
    parts: list[str] = []
    if p.rul_hours is not None and p.rul_hours <= RUL_CRITICAL_H:
        severity = AlertSeverity.CRITICAL
        parts.append(f"estimated remaining life {p.rul_hours:.0f} h")
    elif p.rul_hours is not None and p.rul_hours <= RUL_HIGH_H:
        severity = AlertSeverity.HIGH
        parts.append(f"estimated remaining life {p.rul_hours:.0f} h")
    if p.degradation >= DEGRADATION_HIGH:
        severity = max_severity(severity, AlertSeverity.HIGH)
    elif p.degradation >= DEGRADATION_WARNING:
        severity = max_severity(severity, AlertSeverity.WARNING)
    if severity is None:
        return None
    parts.insert(0, f"estimated health {100 * (1 - p.degradation):.0f} %")
    urgent = severity == AlertSeverity.CRITICAL
    return Condition(
        asset_id=m.asset_id,
        rule=AlertRule.HEALTH,
        dedup_key="health",
        severity=severity,
        title=f"{m.tag} {'end of life approaching' if urgent else 'wear detected'}",
        description=f"{'; '.join(parts).capitalize()} (model {p.model_version}). {_MODEL_NOTE}",
        recommended_action=(
            "Schedule maintenance before the estimated end of life; prepare parts and plan "
            "downtime."
            if urgent or severity == AlertSeverity.HIGH
            else "Add the machine to the next planned maintenance window and watch the trend."
        ),
        source_type="prediction",
        source_id=p.id,
        evidence={
            "degradation": p.degradation,
            "rul_hours": p.rul_hours,
            "model_version": p.model_version,
        },
        simulated=m.simulated,
    )


def anomaly_condition(m: MachineFacts, a: AnomalyFacts) -> Condition:
    """One open anomaly episode (milestone 5). A new episode is a new condition."""
    severity = AlertSeverity.CRITICAL if a.severity == "critical" else AlertSeverity.WARNING
    if a.alert:
        severity = max_severity(severity, AlertSeverity.HIGH)
    kind = a.status.replace("_", " ")
    return Condition(
        asset_id=m.asset_id,
        rule=AlertRule.ANOMALY,
        dedup_key=str(a.id),
        severity=severity,
        title=f"{m.tag} anomaly: {a.category.replace('_', ' ')} ({kind})",
        description=(
            ("; ".join(a.reasons) + ". " if a.reasons else "")
            + "Multivariate anomaly detection compared the machine with its normal behaviour "
            + "at the current load."
            + (" An investigation alert was raised." if a.alert else "")
        ),
        recommended_action=_CATEGORY_ACTIONS.get(
            a.category, "Review the anomaly's sensor contributions on the machine page."
        ),
        source_type="anomaly",
        source_id=a.id,
        evidence={"category": a.category, "status": a.status, "investigation": a.alert},
        simulated=m.simulated,
    )


def max_severity(a: AlertSeverity | None, b: AlertSeverity) -> AlertSeverity:
    order = list(AlertSeverity)
    return b if a is None or order.index(b) > order.index(a) else a


def conditions_for(
    m: MachineFacts, predictions: list[PredictionFacts], anomalies: list[AnomalyFacts]
) -> list[Condition]:
    """Every condition currently present on one machine. Offline machines only raise the
    offline alert: their other inputs are stale."""
    out: list[Condition] = []
    if (c := threshold_condition(m)) is not None:
        out.append(c)
    if m.state == MachineState.OFFLINE:
        return out
    if (c := failure_risk_condition(m, predictions)) is not None:
        out.append(c)
    if (c := health_condition(m, predictions[0] if predictions else None)) is not None:
        out.append(c)
    out.extend(anomaly_condition(m, a) for a in anomalies)
    return out


__all__ = [
    "AnomalyFacts",
    "Condition",
    "MachineFacts",
    "PredictionFacts",
    "anomaly_condition",
    "conditions_for",
    "failure_risk_condition",
    "health_condition",
    "max_severity",
    "threshold_condition",
]
