"""Machine state evaluation: telemetry + limits -> NORMAL / DEGRADED / WARNING / CRITICAL.

Rules, per metric (the worst metric wins):

* CRITICAL  value at or beyond an alarm limit
* WARNING   value at or beyond a warning limit, or the sensor reported no value
* DEGRADED  value within the last quarter of the gap between normal and the warning limit,
            measured as 25 % of the warning-to-alarm distance (scale-free, so it works the
            same for 60 rpm gearboxes and 3000 rpm pumps)
* NORMAL    otherwise

OFFLINE is not decided here — it comes from the absence of telemetry (see ``ingest``).
"""

from dataclasses import dataclass

from app.models.enums import MachineState

DEGRADED_BAND = 0.25

_SEVERITY = {
    MachineState.NORMAL: 0,
    MachineState.DEGRADED: 1,
    MachineState.WARNING: 2,
    MachineState.CRITICAL: 3,
}


@dataclass(frozen=True)
class Limit:
    warn_low: float | None = None
    alarm_low: float | None = None
    warn_high: float | None = None
    alarm_high: float | None = None


@dataclass(frozen=True)
class Evaluation:
    state: MachineState
    reasons: tuple[str, ...]  # human-readable, worst first


def _check(metric: str, value: float, lim: Limit) -> tuple[MachineState, str] | None:
    if lim.alarm_high is not None and value >= lim.alarm_high:
        return MachineState.CRITICAL, f"{metric} {value:g} ≥ alarm {lim.alarm_high:g}"
    if lim.alarm_low is not None and value <= lim.alarm_low:
        return MachineState.CRITICAL, f"{metric} {value:g} ≤ alarm {lim.alarm_low:g}"
    if lim.warn_high is not None and value >= lim.warn_high:
        return MachineState.WARNING, f"{metric} {value:g} ≥ warning {lim.warn_high:g}"
    if lim.warn_low is not None and value <= lim.warn_low:
        return MachineState.WARNING, f"{metric} {value:g} ≤ warning {lim.warn_low:g}"
    if lim.warn_high is not None and lim.alarm_high is not None:
        edge = lim.warn_high - DEGRADED_BAND * (lim.alarm_high - lim.warn_high)
        if value >= edge:
            return MachineState.DEGRADED, f"{metric} {value:g} approaching {lim.warn_high:g}"
    if lim.warn_low is not None and lim.alarm_low is not None:
        edge = lim.warn_low + DEGRADED_BAND * (lim.warn_low - lim.alarm_low)
        if value <= edge:
            return MachineState.DEGRADED, f"{metric} {value:g} approaching {lim.warn_low:g}"
    return None


def evaluate(metrics: dict[str, float | None], limits: dict[str, Limit]) -> Evaluation:
    """Evaluate one reading. Metrics without configured limits are only checked for gaps."""
    findings: list[tuple[MachineState, str]] = []
    for metric, value in metrics.items():
        if value is None:
            findings.append((MachineState.WARNING, f"{metric}: no data from sensor"))
            continue
        lim = limits.get(metric)
        if lim is not None and (hit := _check(metric, value, lim)) is not None:
            findings.append(hit)

    if not findings:
        return Evaluation(MachineState.NORMAL, ())
    findings.sort(key=lambda f: _SEVERITY[f[0]], reverse=True)
    return Evaluation(findings[0][0], tuple(reason for _, reason in findings))
