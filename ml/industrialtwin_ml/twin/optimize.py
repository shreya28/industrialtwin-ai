"""Multi-objective operating-point optimisation on the digital twin.

Objectives (all minimised; each comes from simulating steady operation at the point):

- ``energy_kw``: mean electrical power;
- ``health_stress``: relative stress index (``outcomes.health_stress``; 1.0 = rated load);
- ``energy_per_output``: kWh per rated-output hour, the operational-efficiency measure;
- ``downtime_risk``: the trained failure-risk model's score for sustained operation at the
  point; alarm-limit proximity where no model is loaded.

Constraints: deliver at least ``demand_pct`` of rated output, and keep every simulated
reading inside its *warning* limits (a safety margin before alarms).

Two stages keep it fast and transparent. Stage 1 simulates a grid of operating points and
keeps the feasible, Pareto-optimal ones (scored with alarm proximity as the risk measure).
Stage 2 runs the failure-risk model on the best Pareto points (by weighted score) and on the
current point, and picks the best by weighted score with the model's risk. Objectives are
min-max normalised over the candidates being compared before weighting.

The result is a recommendation about a *simulated* machine. Nothing here commands a machine.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
from industrialtwin_common.fleet import MachineSpec

from industrialtwin_ml.predict import Predictor
from industrialtwin_ml.twin.outcomes import (
    PROXIMITY_SOURCE,
    downtime_risk,
    model_in_range,
    model_outlook,
    summarize,
)
from industrialtwin_ml.twin.whatif import (
    LOAD_RANGE,
    SPEED_PCT_RANGE,
    OperatingPoint,
    TwinInputError,
    expected_output,
    simulate,
)

OBJECTIVES = ("energy_kw", "health_stress", "energy_per_output", "downtime_risk")
EVAL_MIN = 60  # simulated minutes per candidate (steady state after the switch)
SETTLE_MIN = 30  # ...of which the first 30 are the transition and not scored
LOAD_STEP = 5.0
SPEED_STEP = 5.0
MODEL_EVALS = 8  # Pareto points the failure-risk model scores in stage 2
DEMAND_EPS = 0.05  # percentage points (rounding of the demand)
MIN_GAIN_PCT = 1.0  # weighted objective improvement needed before recommending a change


@dataclass(frozen=True)
class Weights:
    energy: float = 1.0
    health: float = 1.0
    efficiency: float = 1.0
    risk: float = 1.0

    def __post_init__(self) -> None:
        values = (self.energy, self.health, self.efficiency, self.risk)
        if any(v < 0 for v in values) or sum(values) <= 0:
            raise TwinInputError("weights must be >= 0 and not all zero")

    def vector(self) -> np.ndarray:
        return np.array([self.energy, self.health, self.efficiency, self.risk], dtype=float)


@dataclass
class Candidate:
    point: OperatingPoint
    objectives: dict[str, float]
    output_pct: float
    feasible: bool
    violations: list[str]
    risk_source: str = PROXIMITY_SOURCE
    pareto: bool = False
    score: float | None = None
    outlook: dict[str, Any] | None = None
    summary: dict[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self, detail: bool = False) -> dict[str, Any]:
        out = {
            "point": self.point.to_dict(),
            "objectives": {k: round(v, 4) for k, v in self.objectives.items()},
            "output_pct": round(self.output_pct, 2),
            "feasible": self.feasible,
            "violations": self.violations,
            "risk_source": self.risk_source,
            "pareto": self.pareto,
            "score": None if self.score is None else round(self.score, 4),
        }
        if detail:
            out["outlook"] = self.outlook
            out["summary"] = self.summary
        return out


def _solve_load(
    spec: MachineSpec, speed_pct: float | None, demand: float, ambient: float | None
) -> float | None:
    """Load at which the expected output equals ``demand`` (output rises with load)."""
    lo, hi = LOAD_RANGE
    if expected_output(spec, OperatingPoint(hi, speed_pct, ambient)) < demand:
        return None
    if expected_output(spec, OperatingPoint(lo, speed_pct, ambient)) >= demand:
        return lo
    for _ in range(40):
        mid = (lo + hi) / 2
        if expected_output(spec, OperatingPoint(mid, speed_pct, ambient)) >= demand:
            hi = mid
        else:
            lo = mid
    return round(hi + 0.01, 2)  # just above the demand


def grid(spec: MachineSpec, current: OperatingPoint, demand_pct: float) -> list[OperatingPoint]:
    """Candidate controls. Centrifugal machines on a VFD draw power by speed alone, so only
    speed varies for them (load stays as it is); fixed-speed machines vary load; other VFD
    machines vary both. Points that meet the demand exactly are added to the grid."""
    amb, demand = current.ambient_c, demand_pct / 100
    loads = list(np.arange(LOAD_RANGE[0], LOAD_RANGE[1] + 1e-9, LOAD_STEP))
    speeds = list(np.arange(SPEED_PCT_RANGE[0], SPEED_PCT_RANGE[1] + 1e-9, SPEED_STEP))
    points: list[OperatingPoint] = []
    if spec.speed_control != "vfd":
        exact = _solve_load(spec, None, demand, amb)
        points = [
            OperatingPoint(float(u), None, amb) for u in [*loads, *([exact] if exact else [])]
        ]
    elif spec.affinity_load:  # output = speed
        exact_speed = demand * 100 + 0.01
        if SPEED_PCT_RANGE[0] <= exact_speed <= SPEED_PCT_RANGE[1]:
            speeds.append(exact_speed)
        points = [OperatingPoint(current.load_pct, float(s), amb) for s in speeds]
    else:
        for s in speeds:
            exact = _solve_load(spec, float(s), demand, amb)
            for u in [*loads, *([exact] if exact else [])]:
                points.append(OperatingPoint(float(u), float(s), amb))
    return points


def evaluate(
    spec: MachineSpec,
    point: OperatingPoint,
    *,
    start_health: float,
    demand_pct: float,
    start: datetime,
    current: OperatingPoint,
    seed: int,
) -> Candidate:
    # Steady load (no load fluctuation): points are compared on their steady state, and
    # the delivered output equals the expected output the demand is checked against.
    frame = simulate(
        spec.model_copy(update={"utilization_volatility": 0.0}),
        point,
        start_health=start_health,
        horizon_min=EVAL_MIN,
        start=start,
        initial=current,
        seed=seed,
    )
    steady = frame.iloc[SETTLE_MIN:]
    summary = summarize(spec, steady)
    violations = [
        f"{m} beyond its warning limit"
        for m, s in summary["limits"]["sensors"].items()
        if s["minutes_beyond_warning"] > 0
    ]
    expected = 100 * expected_output(spec, point)
    if expected < demand_pct - DEMAND_EPS:
        violations.append(f"delivers {expected:.1f} % output, demand {demand_pct} %")
    epo = summary["energy_per_output_kwh"]
    return Candidate(
        point=point,
        objectives={
            "energy_kw": float(summary["mean_power_kw"]),
            "health_stress": float(summary["health_stress"]["index"]),
            "energy_per_output": float(epo) if epo is not None else float("inf"),
            "downtime_risk": float(summary["limits"]["alarm_proximity"]),
        },
        output_pct=float(summary["output_pct"]),
        feasible=not violations,
        violations=violations,
        summary=summary,
    )


def pareto_front(cands: list[Candidate]) -> list[Candidate]:
    """Non-dominated candidates (all objectives minimised)."""
    values = np.array([[c.objectives[o] for o in OBJECTIVES] for c in cands])
    front = []
    for i, c in enumerate(cands):
        dominated = np.any(np.all(values <= values[i], axis=1) & np.any(values < values[i], axis=1))
        if not dominated:
            front.append(c)
    return front


def score(cands: list[Candidate], weights: Weights) -> None:
    """Weighted sum of min-max normalised objectives over ``cands`` (lower is better)."""
    values = np.array([[c.objectives[o] for o in OBJECTIVES] for c in cands], dtype=float)
    lo, hi = values.min(axis=0), values.max(axis=0)
    span = np.where(hi - lo > 1e-12, hi - lo, 1.0)
    w = weights.vector() / weights.vector().sum()
    for c, row in zip(cands, (values - lo) / span, strict=True):
        c.score = float(row @ w)


def _differs(a: OperatingPoint, b: OperatingPoint) -> bool:
    if abs(a.load_pct - b.load_pct) >= 0.5:
        return True
    return (a.speed_pct is None) != (b.speed_pct is None) or (
        a.speed_pct is not None
        and b.speed_pct is not None
        and abs(a.speed_pct - b.speed_pct) >= 0.5
    )


def weighted_gain(base: Candidate, best: Candidate, weights: Weights) -> float:
    """Weighted mean relative improvement of ``best`` over ``base``, in percent."""
    w = weights.vector() / weights.vector().sum()
    gains = [
        (base.objectives[o] - best.objectives[o]) / abs(base.objectives[o])
        if base.objectives[o]
        else 0.0
        for o in OBJECTIVES
    ]
    return float(100 * np.dot(w, gains))


def optimize(
    spec: MachineSpec,
    current: OperatingPoint,
    *,
    start_health: float,
    demand_pct: float,
    weights: Weights,
    start: datetime,
    predictor: Predictor | None = None,
    seed: int = 0,
) -> dict[str, Any]:
    if not 0 < demand_pct <= 100:
        raise TwinInputError("demand_pct must be within (0, 100]")

    def run(point: OperatingPoint) -> Candidate:
        return evaluate(
            spec,
            point,
            start_health=start_health,
            demand_pct=demand_pct,
            start=start,
            current=current,
            seed=seed,
        )

    baseline = run(current)
    cands = [run(p) for p in grid(spec, current, demand_pct)]
    feasible = [c for c in cands if c.feasible]
    if not feasible:
        return {
            "status": "infeasible",
            "detail": "no simulated operating point meets the demand inside warning limits",
            "baseline": baseline.to_dict(detail=True),
            "evaluated": len(cands),
        }
    front = pareto_front(feasible)
    for c in front:
        c.pareto = True
    score(front, weights)

    # Stage 2: the failure-risk model on the leading Pareto points and the current point.
    shortlist = sorted(front, key=lambda c: c.score or 0.0)[:MODEL_EVALS]
    finalists = [*shortlist, baseline]
    # The model scores every finalist or none, so their risks stay on one scale.
    risk_source = PROXIMITY_SOURCE
    if predictor is not None:
        for c in finalists:
            c.outlook = model_outlook(
                predictor, spec, c.point, start_health=start_health, start=start, seed=seed
            )
        use_model = all(model_in_range(c.outlook or {}) for c in finalists)
        for c in finalists:
            risk, risk_source = downtime_risk(
                c.outlook or {}, c.summary["limits"], use_model=use_model
            )
            c.objectives["downtime_risk"], c.risk_source = risk, risk_source
    score(finalists, weights)
    ranked = sorted((c for c in finalists if c.feasible), key=lambda c: c.score or 0.0)
    best = ranked[0] if ranked else None
    gain = weighted_gain(baseline, best, weights) if best is not None else 0.0
    improves = (
        best is not None
        and best is not baseline
        and _differs(best.point, baseline.point)
        and (not baseline.feasible or gain >= MIN_GAIN_PCT)
    )
    return {
        "status": "ok",
        "evaluated": len(cands),
        "feasible": len(feasible),
        "pareto": [c.to_dict() for c in front],
        "finalists": [c.to_dict() for c in shortlist],
        "baseline": baseline.to_dict(detail=True),
        "best": best.to_dict(detail=True) if best is not None else None,
        "recommend_change": improves,
        "weighted_gain_pct": round(gain, 2),
        "risk_source": risk_source,
    }


__all__ = ["OBJECTIVES", "Candidate", "Weights", "evaluate", "grid", "optimize", "pareto_front"]
