"""What-if simulation on the digital twin.

The twin is the simulator's own physics model (``industrialtwin_common.physics``) set up
with the machine's nameplate data from ``fleet.json``. A what-if run changes the operating
controls a plant operator actually has (load, VFD speed, cooling-air temperature) and, if
asked, injects an abnormal condition, then reports what the model says happens to
temperature, vibration, pressure, speed and power.

Everything here is **simulated**: the twin is the same model that generates this project's
synthetic telemetry, so a what-if result shows what that model predicts, not a measurement.
Nothing here can command a machine.

Runs are deterministic for a given seed, and a baseline and its modification share the seed
("common random numbers"), so differences between them come from the parameters, not noise.
"""

import random
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

import pandas as pd
from industrialtwin_common.fleet import MachineSpec
from industrialtwin_common.messages import Scenario
from industrialtwin_common.physics import MachineModel

from industrialtwin_ml.config import METRICS

STEP_S = 10.0  # physics step; readings are kept at the last step of each minute
LOAD_RANGE = (20.0, 100.0)  # % utilisation the twin will simulate
SPEED_RANGE = (0.55, 1.0)  # VFD speed command, fraction of rated (no overspeed)
AMBIENT_RANGE = (-10.0, 50.0)
MAX_HORIZON_MIN = 24 * 60
# The VFD speed range in % of rated, rounded: 0.55 * 100 is 55.00000000000001 in floating point.
SPEED_PCT_RANGE = (round(SPEED_RANGE[0] * 100, 6), round(SPEED_RANGE[1] * 100, 6))
WHATIF_SCENARIOS = (
    Scenario.DEGRADATION,
    Scenario.BEARING_WEAR,
    Scenario.OVERHEATING,
    Scenario.PRESSURE_DROP,
    Scenario.POWER_SURGE,
)


class TwinInputError(ValueError):
    """A what-if request outside what the twin can simulate."""


@dataclass(frozen=True)
class OperatingPoint:
    """Controls of one run. ``speed_pct`` (VFD machines only) overrides the drive's
    load-following speed curve; None keeps it."""

    load_pct: float
    speed_pct: float | None = None
    ambient_c: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AbnormalCondition:
    scenario: Scenario
    intensity: float = 1.0
    start_min: float = 0.0


def controls(spec: MachineSpec) -> dict[str, Any]:
    """What the twin lets a user change for this machine, with the allowed ranges."""
    return {
        "load_pct": {"min": LOAD_RANGE[0], "max": LOAD_RANGE[1], "unit": "%"},
        "speed_pct": (
            {"min": SPEED_PCT_RANGE[0], "max": SPEED_PCT_RANGE[1], "unit": "% of rated"}
            if spec.speed_control == "vfd"
            else None
        ),
        "ambient_c": {"min": AMBIENT_RANGE[0], "max": AMBIENT_RANGE[1], "unit": "degC"},
        "scenarios": [s.value for s in WHATIF_SCENARIOS],
        "max_horizon_min": MAX_HORIZON_MIN,
    }


def validate(spec: MachineSpec, point: OperatingPoint) -> None:
    if not LOAD_RANGE[0] <= point.load_pct <= LOAD_RANGE[1]:
        raise TwinInputError(f"load_pct must be within {LOAD_RANGE}")
    if point.speed_pct is not None:
        if spec.speed_control != "vfd":
            raise TwinInputError(f"{spec.machine_id} is fixed-speed: speed cannot be set")
        if not SPEED_PCT_RANGE[0] <= point.speed_pct <= SPEED_PCT_RANGE[1]:
            raise TwinInputError(f"speed_pct must be within {list(SPEED_PCT_RANGE)}")
    if point.ambient_c is not None and not AMBIENT_RANGE[0] <= point.ambient_c <= AMBIENT_RANGE[1]:
        raise TwinInputError(f"ambient_c must be within {AMBIENT_RANGE}")


def output_fraction(spec: MachineSpec, utilization_pct: float, rpm: float) -> float:
    """Useful output as a fraction of rated. Centrifugal machines (pumps, fans) on a VFD
    deliver flow in proportion to speed (affinity law); throttled ones deliver what the
    throttle passes (the load). Other machines deliver load x speed (torque x speed)."""
    speed = rpm / spec.rated_rpm
    load = utilization_pct / 100
    if spec.affinity_load:
        return speed if spec.speed_control == "vfd" else load
    return load * speed


def expected_output(spec: MachineSpec, point: OperatingPoint) -> float:
    """Steady-state output fraction for the controls (deterministic: no noise, no lag)."""
    model = MachineModel(spec, random.Random(0))  # noqa: S311 - simulation noise, not security
    _apply(model, point)
    return output_fraction(spec, point.load_pct, model.target_rpm())


def _apply(model: MachineModel, point: OperatingPoint) -> None:
    model.load_target = point.load_pct
    model.speed_setpoint = None if point.speed_pct is None else point.speed_pct / 100
    model.ambient_c = point.ambient_c


def simulate(
    spec: MachineSpec,
    point: OperatingPoint,
    *,
    start_health: float,
    horizon_min: int,
    start: datetime,
    initial: OperatingPoint | None = None,
    condition: AbnormalCondition | None = None,
    seed: int = 0,
) -> pd.DataFrame:
    """One run, one row per minute (the last reading of each minute, as the models use).

    The machine starts in steady state at ``initial`` (default: ``point``) and is switched
    to ``point`` at ``start``. Columns: the seven metrics, ``health`` (the model's ground
    truth, never a model input) and ``output_frac``.
    """
    validate(spec, point)
    if initial is not None:
        validate(spec, initial)
    if not 1 <= horizon_min <= MAX_HORIZON_MIN:
        raise TwinInputError(f"horizon_min must be within [1, {MAX_HORIZON_MIN}]")
    if not 0.1 <= start_health <= 1.0:
        raise TwinInputError("start_health must be within [0.1, 1.0]")
    rng = random.Random(seed)  # noqa: S311 - simulation noise, not security
    model = MachineModel(spec.model_copy(update={"initial_health": start_health}), rng)
    _apply(model, initial or point)
    model.reset()  # steady state at the starting point
    _apply(model, point)

    steps_per_min = round(60 / STEP_S)
    rows: list[dict[str, float | None]] = []
    for minute in range(horizon_min):
        if condition is not None and model.scenario is None and minute >= condition.start_min:
            model.inject(condition.scenario, condition.intensity)
        metrics = None
        for _ in range(steps_per_min):
            metrics = model.step(STEP_S)
        values: dict[str, float | None] = (
            metrics.model_dump() if metrics is not None else dict.fromkeys(METRICS)
        )
        values["health"] = model.health
        values["output_frac"] = output_fraction(spec, model.utilization, model.rpm)
        rows.append(values)
    index = pd.date_range(pd.Timestamp(start), periods=horizon_min, freq="1min", name="minute")
    return pd.DataFrame(rows, index=index)


__all__ = [
    "SPEED_PCT_RANGE",
    "AbnormalCondition",
    "OperatingPoint",
    "TwinInputError",
    "controls",
    "expected_output",
    "output_fraction",
    "simulate",
    "validate",
]
