"""Simulation-lab operations: a what-if comparison of two operating points, ready to serve.

Both runs start from the same steady state (the baseline point) and share the random seed,
so their difference comes from the parameters alone. The result carries per-minute series
for charts, physical summaries, their deltas, and (when a trained model is loaded) the
failure-risk model's view of sustained operation at each point.
"""

from datetime import datetime
from typing import Any

import pandas as pd
from industrialtwin_common.fleet import MachineSpec

from industrialtwin_ml.predict import Predictor
from industrialtwin_ml.twin.outcomes import compare, model_outlook, summarize
from industrialtwin_ml.twin.whatif import (
    AbnormalCondition,
    OperatingPoint,
    expected_output,
    simulate,
)

SERIES_COLUMNS = (
    "temperature_c",
    "vibration_mm_s",
    "pressure_bar",
    "rpm",
    "power_kw",
    "current_a",
    "health",
    "output_frac",
)
MAX_SERIES_POINTS = 240


def series(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Per-minute values for charts, thinned to at most ``MAX_SERIES_POINTS`` rows."""
    step = max(1, -(-len(frame) // MAX_SERIES_POINTS))
    rows = []
    for minute, (_, row) in enumerate(frame.iterrows()):
        if minute % step and minute != len(frame) - 1:
            continue
        rows.append({"minute": minute, **{c: round(float(row[c]), 4) for c in SERIES_COLUMNS}})
    return rows


def what_if(
    spec: MachineSpec,
    baseline: OperatingPoint,
    modified: OperatingPoint,
    *,
    start_health: float,
    horizon_min: int,
    start: datetime,
    condition: AbnormalCondition | None = None,
    condition_applies_to: str = "modified",
    predictor: Predictor | None = None,
    seed: int = 0,
) -> dict[str, Any]:
    """Simulate ``baseline`` and ``modified`` from the same steady state and compare them.

    ``condition`` (an injected abnormal condition) applies to the modified run by default,
    or to ``"both"`` runs to compare operating points under the same fault.
    """
    on_base = condition if condition_applies_to == "both" else None

    def run(point: OperatingPoint, cond: AbnormalCondition | None) -> pd.DataFrame:
        return simulate(
            spec,
            point,
            start_health=start_health,
            horizon_min=horizon_min,
            start=start,
            initial=baseline,
            condition=cond,
            seed=seed,
        )

    base_frame, mod_frame = run(baseline, on_base), run(modified, condition)
    base_sum, mod_sum = summarize(spec, base_frame), summarize(spec, mod_frame)
    out: dict[str, Any] = {
        "baseline": {
            "point": baseline.to_dict(),
            "expected_output_pct": round(100 * expected_output(spec, baseline), 2),
            "summary": base_sum,
            "series": series(base_frame),
        },
        "modified": {
            "point": modified.to_dict(),
            "expected_output_pct": round(100 * expected_output(spec, modified), 2),
            "summary": mod_sum,
            "series": series(mod_frame),
        },
        "comparison": compare(base_sum, mod_sum),
        "condition": None
        if condition is None
        else {
            "scenario": condition.scenario.value,
            "intensity": condition.intensity,
            "start_min": condition.start_min,
            "applies_to": condition_applies_to,
        },
    }
    if predictor is not None:
        out["model_outlook"] = {
            "baseline": model_outlook(
                predictor, spec, baseline, start_health=start_health, start=start, seed=seed
            ),
            "modified": model_outlook(
                predictor, spec, modified, start_health=start_health, start=start, seed=seed
            ),
            "note": "The failure-risk model applied to sustained, fault-free operation at each "
            "point (simulated readings).",
        }
    return out


__all__ = ["series", "what_if"]
