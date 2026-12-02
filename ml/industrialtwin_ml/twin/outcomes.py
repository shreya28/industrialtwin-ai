"""Outcomes of a simulated run: energy, limits, health stress and the trained models' view.

Health stress is a *relative* index, 1.0 = a healthy machine running steadily at rated
load. It averages two widely used engineering rules of thumb, applied to the simulated
readings:

- thermal ageing: insulation and lubricant life halve for every 10 degC of extra
  temperature (Montsinger's rule, the usual simplification of Arrhenius ageing), so the
  factor is ``2 ** ((T - T_rated) / 10)``;
- vibration: mechanical stress grows with vibration energy, so ``(v / v_rated) ** 2``.

It ranks operating points; it is not a calibrated life prediction. Downtime risk comes from
the trained failure-risk model (milestone 4) when a model is loaded, applied to sustained
operation at the point; otherwise from how close the readings come to their alarm limits.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
from industrialtwin_common.fleet import MachineSpec

from industrialtwin_ml.config import METRICS
from industrialtwin_ml.predict import Predictor
from industrialtwin_ml.twin.whatif import OperatingPoint, simulate

HIGH_CHECKED = ("temperature_c", "vibration_mm_s", "current_a", "power_kw")
LOW_CHECKED = ("pressure_bar",)
REPORTED = ("temperature_c", "vibration_mm_s", "pressure_bar", "rpm", "power_kw", "current_a")
_REFERENCE: dict[str, tuple[float, float]] = {}


def rated_reference(spec: MachineSpec) -> tuple[float, float]:
    """Steady temperature and vibration of a healthy machine at rated load (rated speed)."""
    if spec.machine_id not in _REFERENCE:
        frame = simulate(
            spec,
            OperatingPoint(100.0, 100.0 if spec.speed_control == "vfd" else None),
            start_health=1.0,
            horizon_min=30,
            start=datetime(2000, 1, 1),
        )
        _REFERENCE[spec.machine_id] = (
            float(frame["temperature_c"].iloc[-10:].mean()),
            float(frame["vibration_mm_s"].iloc[-10:].mean()),
        )
    return _REFERENCE[spec.machine_id]


def _limits(spec: MachineSpec) -> dict[str, dict[str, float | None]]:
    return {m: dict(v) for m, v in spec.limits.model_dump().items()}


def limit_status(spec: MachineSpec, frame: pd.DataFrame) -> dict[str, Any]:
    """Minutes beyond each warning/alarm limit, and the closest approach to an alarm
    (0 = at the normal reference, 1 = at the alarm limit)."""
    limits = _limits(spec)
    out: dict[str, Any] = {}
    proximity = 0.0
    for m in (*HIGH_CHECKED, *LOW_CHECKED):
        v = frame[m].astype(float)
        lim = limits[m]
        high = m in HIGH_CHECKED
        warn = lim["warn_high" if high else "warn_low"]
        alarm = lim["alarm_high" if high else "alarm_low"]
        if warn is None or alarm is None:
            continue
        beyond_warn = (v >= warn) if high else (v <= warn)
        beyond_alarm = (v >= alarm) if high else (v <= alarm)
        # Normal reference: the warning limit minus two warning-to-alarm spans (the same
        # scale the models normalise with), so 0..1 runs from comfortable to alarm.
        span = abs(alarm - warn)
        base = warn - 2 * span if high else warn + 2 * span
        worst = float(v.max() if high else v.min())
        prox = (worst - base) / (alarm - base)
        proximity = max(proximity, prox)
        out[m] = {
            "minutes_beyond_warning": int(beyond_warn.sum()),
            "minutes_beyond_alarm": int(beyond_alarm.sum()),
            "worst": round(worst, 3),
            "warning": warn,
            "alarm": alarm,
        }
    return {"sensors": out, "alarm_proximity": round(proximity, 3)}


def health_stress(spec: MachineSpec, frame: pd.DataFrame) -> dict[str, float]:
    t_ref, v_ref = rated_reference(spec)
    thermal = float(np.mean(np.exp2((frame["temperature_c"].astype(float) - t_ref) / 10)))
    vib = float(np.mean((frame["vibration_mm_s"].astype(float) / v_ref) ** 2))
    return {
        "index": round(0.5 * thermal + 0.5 * vib, 4),
        "thermal_ageing": round(thermal, 4),
        "vibration": round(vib, 4),
    }


def summarize(spec: MachineSpec, frame: pd.DataFrame) -> dict[str, Any]:
    """Physical outcome of a run (simulated readings only)."""
    hours = len(frame) / 60
    power = frame["power_kw"].astype(float)
    output = frame["output_frac"].astype(float)
    energy = float(power.sum() / 60)
    produced = float(output.sum() / 60)  # rated-output hours
    metrics = {
        m: {
            "mean": round(float(frame[m].mean()), 3),
            "min": round(float(frame[m].min()), 3),
            "max": round(float(frame[m].max()), 3),
        }
        for m in REPORTED
    }
    return {
        "minutes": len(frame),
        "metrics": metrics,
        "energy_kwh": round(energy, 3),
        "mean_power_kw": round(energy / hours, 3) if hours else None,
        "output_pct": round(100 * float(output.mean()), 2),
        "energy_per_output_kwh": round(energy / produced, 3) if produced > 0 else None,
        "health_start": round(float(frame["health"].iloc[0]), 4),
        "health_end": round(float(frame["health"].iloc[-1]), 4),
        "health_stress": health_stress(spec, frame),
        "limits": limit_status(spec, frame),
    }


def model_outlook(
    predictor: Predictor | None,
    spec: MachineSpec,
    point: OperatingPoint,
    *,
    start_health: float,
    start: datetime,
    seed: int = 0,
) -> dict[str, Any]:
    """The trained models' view of *sustained* operation at ``point``: the predictor is fed
    the window it needs (``history_min`` + 30 minutes) simulated at that point."""
    if predictor is None:
        return {"available": False, "reason": "no trained model is loaded"}
    minutes = predictor.history_min + 30
    frame = simulate(
        spec,
        point,
        start_health=start_health,
        horizon_min=minutes,
        start=pd.Timestamp(start) - pd.Timedelta(minutes=minutes),
        seed=seed,
    )
    readings = frame[list(METRICS)]
    limits = _limits(spec)
    pred = predictor.predict(readings, limits, spec.machine_type)
    assess = predictor.assess(readings, limits, spec.machine_type)
    if pred is None:
        return {"available": False, "reason": "not enough simulated history"}
    return {
        "available": True,
        "model_version": predictor.version,
        "failure_risk": pred.failure_risk,
        "failure_risk_level": pred.failure_risk_level,
        "degradation": pred.degradation,
        "anomaly_severity": assess.severity if assess else None,
        "anomaly_status": assess.status if assess else None,
        "out_of_range_features": pred.out_of_range_features,
    }


# Above this share of features outside the training 1-99 % range the failure-risk model
# is extrapolating (operating points it never saw), so its score is not used for ranking.
MAX_OUT_OF_RANGE = 0.05
MODEL_SOURCE = "failure-risk model"
PROXIMITY_SOURCE = "alarm-limit proximity"
EXTRAPOLATION_SOURCE = (
    "alarm-limit proximity (the failure-risk model's inputs fall outside its training range "
    "at these points, so its score is not used)"
)


def model_in_range(outlook: dict[str, Any]) -> bool:
    """True when the model outlook exists and its inputs are inside the training range."""
    return bool(outlook.get("available")) and (
        float(outlook.get("out_of_range_features") or 0.0) <= MAX_OUT_OF_RANGE
    )


def downtime_risk(
    outlook: dict[str, Any], limits: dict[str, Any], *, use_model: bool | None = None
) -> tuple[float, str]:
    """(risk 0..1, source). The model's failure risk when it is usable, else alarm proximity.

    ``use_model`` lets a caller decide once for a set of points so their scores stay
    comparable; by default the outlook's own range check decides.
    """
    if use_model is None:
        use_model = model_in_range(outlook)
    if use_model:
        return float(outlook["failure_risk"]), MODEL_SOURCE
    source = EXTRAPOLATION_SOURCE if outlook.get("available") else PROXIMITY_SOURCE
    return float(min(1.0, max(0.0, limits["alarm_proximity"]))), source


@dataclass(frozen=True)
class Delta:
    baseline: float | None
    modified: float | None

    def to_dict(self) -> dict[str, Any]:
        b, m = self.baseline, self.modified
        change = None if b is None or m is None else round(m - b, 4)
        pct = None if change is None or not b else round(100 * change / abs(b), 2)
        return {"baseline": b, "modified": m, "change": change, "change_pct": pct}


def compare(base: dict[str, Any], mod: dict[str, Any]) -> dict[str, Any]:
    """Side-by-side deltas of two ``summarize`` outputs (modified - baseline)."""
    out: dict[str, Any] = {
        f"{m}_mean": Delta(base["metrics"][m]["mean"], mod["metrics"][m]["mean"]).to_dict()
        for m in REPORTED
    }
    for key in ("energy_kwh", "mean_power_kw", "output_pct", "energy_per_output_kwh"):
        out[key] = Delta(base[key], mod[key]).to_dict()
    out["health_stress"] = Delta(
        base["health_stress"]["index"], mod["health_stress"]["index"]
    ).to_dict()
    out["alarm_proximity"] = Delta(
        base["limits"]["alarm_proximity"], mod["limits"]["alarm_proximity"]
    ).to_dict()
    return out


__all__ = [
    "EXTRAPOLATION_SOURCE",
    "MAX_OUT_OF_RANGE",
    "MODEL_SOURCE",
    "PROXIMITY_SOURCE",
    "compare",
    "downtime_risk",
    "health_stress",
    "limit_status",
    "model_in_range",
    "model_outlook",
    "rated_reference",
    "summarize",
]
