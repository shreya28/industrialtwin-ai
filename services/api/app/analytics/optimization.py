"""Baseline vs optimised operating points for a set of machines, next to measured figures.

This reuses the milestone-6 optimiser (``industrialtwin_ml.twin.optimize`` through the
simulation lab's helpers): for each machine, the twin simulates its current operating point
and searches for the point with the best weighted trade-off that still meets the same demand
inside every warning limit. Everything on the optimised side is **simulated**. Measured
average power over the selected range is shown beside it from the rollups and is labelled as
measured; it is context, not the baseline the optimiser compared against.

Nothing is applied to any machine: physical control is disabled.
"""

from typing import Any

from fastapi import HTTPException, status
from industrialtwin_ml.twin.optimize import EVAL_MIN, MIN_GAIN_PCT, OBJECTIVES, SETTLE_MIN, Weights
from industrialtwin_ml.twin.whatif import TwinInputError
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.metrics import Collected, r
from app.analytics.scope import Scope
from app.api.access import Access
from app.api.v1.routes.simulations import _context, _optimize
from app.auth.permissions import Permission
from app.ml.twin import SIMULATED_NOTE
from app.schemas.analytics import Objectives, OptimizationMachine, OptimizationReport
from app.telemetry.runtime import TelemetryRuntime

MAX_MACHINES = 12

CONSTRAINTS = [
    "Meet the same output demand as the current operating point.",
    "Every simulated sensor stays inside its warning limit.",
    "Load and speed stay within the range the twin can simulate.",
]
ASSUMPTIONS = [
    "The current operating point is the latest reading (nameplate values if there is none); "
    "starting health is the latest prediction.",
    f"Each candidate is simulated for {EVAL_MIN} minutes; the first {SETTLE_MIN} are the "
    "transition and are not scored.",
    "Downtime risk comes from the trained failure-risk model when every finalist is within "
    "its range, otherwise from proximity to warning limits (risk_source says which).",
    f"A change is recommended only when the weighted improvement is at least {MIN_GAIN_PCT}%.",
    "Measured average power is from telemetry over the selected range. The machine did not "
    "necessarily run at the current operating point all that time, so it is context for the "
    "simulation, not its baseline.",
]


def _objectives(candidate: dict[str, Any] | None) -> Objectives | None:
    if not candidate:
        return None
    o = candidate.get("objectives") or {}
    return Objectives(**{k: o.get(k) for k in OBJECTIVES})


def _change(base: Objectives | None, best: Objectives | None) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for k in OBJECTIVES:
        b = getattr(base, k) if base else None
        o = getattr(best, k) if best else None
        out[k] = r(100.0 * (o - b) / abs(b)) if b and o is not None else None
    return out


async def compare(
    session: AsyncSession,
    access: Access,
    runtime: TelemetryRuntime,
    scope: Scope,
    data: Collected,
    weights: dict[str, float],
) -> OptimizationReport:
    if len(scope.machines) > MAX_MACHINES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Select at most {MAX_MACHINES} machines to optimise (found {len(scope.machines)})",
        )
    for sid in scope.site_ids:
        access.require(Permission.SIMULATIONS_RUN, sid)
    try:
        w = Weights(**weights)
    except (TypeError, TwinInputError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    twin = runtime.twin
    machines: list[OptimizationMachine] = []
    for m in scope.machines:
        agg = data.machine(m.id)
        ref = {
            "machine_id": m.id,
            "tag": m.tag,
            "name": m.name,
            "machine_type": m.machine_type,
            "site_id": m.site_id,
            "site_code": m.site_code,
            "measured_avg_power_kw": r(agg.avg_power_kw, 2),
            "measured_coverage_pct": r(agg.coverage_pct),
        }
        empty: dict[str, Any] = {
            "demand_pct": None,
            "baseline_point": None,
            "optimized_point": None,
            "baseline": None,
            "optimized": None,
            "change_pct": {k: None for k in OBJECTIVES},
            "recommend_change": False,
            "weighted_gain_pct": None,
            "risk_source": None,
        }
        try:
            ctx = await _context(session, access, twin, m.id, run=True)
            demand, result, _version = await _optimize(
                ctx,
                twin,
                current=ctx.current,
                health=ctx.health,
                demand_pct=None,
                weights=w,
                use_model=True,
            )
        except HTTPException as exc:
            if exc.status_code not in (
                status.HTTP_503_SERVICE_UNAVAILABLE,
                status.HTTP_422_UNPROCESSABLE_CONTENT,
            ):
                raise
            machines.append(
                OptimizationMachine(**ref, **empty, status="error", detail=str(exc.detail))
            )
            continue
        base = result.get("baseline")
        best = result.get("best")
        if result.get("status") != "ok":
            machines.append(
                OptimizationMachine(
                    **ref,
                    **{
                        **empty,
                        "demand_pct": demand,
                        "baseline_point": base.get("point") if base else None,
                        "baseline": _objectives(base),
                    },
                    status="infeasible",
                    detail=result.get("detail"),
                )
            )
            continue
        b, o = _objectives(base), _objectives(best)
        machines.append(
            OptimizationMachine(
                **ref,
                status="ok",
                detail=None,
                demand_pct=demand,
                baseline_point=base.get("point") if base else None,
                optimized_point=best.get("point") if best else None,
                baseline=b,
                optimized=o,
                change_pct=_change(b, o),
                recommend_change=bool(result.get("recommend_change")),
                weighted_gain_pct=result.get("weighted_gain_pct"),
                risk_source=result.get("risk_source"),
            )
        )
    ok = [x for x in machines if x.status == "ok"]

    def total(side: str) -> float | None:
        values = [getattr(getattr(x, side), "energy_kw", None) for x in ok]
        clean = [v for v in values if v is not None]
        return r(sum(clean), 2) if clean else None

    measured = [x.measured_avg_power_kw for x in machines if x.measured_avg_power_kw is not None]
    return OptimizationReport(
        note=SIMULATED_NOTE,
        weights={k: float(v) for k, v in weights.items()},
        constraints=CONSTRAINTS,
        assumptions=ASSUMPTIONS,
        machines=machines,
        simulated_totals={
            "baseline_energy_kw": total("baseline"),
            "optimized_energy_kw": total("optimized"),
            "machines_optimized": float(len(ok)),
            "machines_recommending_change": float(sum(1 for x in ok if x.recommend_change)),
        },
        measured_totals={
            "avg_power_kw": r(sum(measured), 2) if measured else None,
            "machines_with_power": float(len(measured)),
        },
    )


__all__ = ["MAX_MACHINES", "compare"]
