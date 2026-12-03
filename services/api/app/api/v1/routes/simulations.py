"""Simulation lab: what-if simulation, multi-objective optimisation, AI recommendations and
reinforcement-learning control, all on the digital twin (milestone 6).

**Everything here is simulated and physical control is disabled.** No endpoint sends a
command to a machine or to the simulator; results are what the twin's physics model (and,
where loaded, the trained failure-risk model) say would happen.

Errors: 503 no nameplate data (``FLEET_FILE``) or machine not in it · 404 unknown machine,
run or RL policy · 422 parameters outside what the twin can simulate.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status
from industrialtwin_common.messages import Scenario
from industrialtwin_ml.twin.control import (
    demand_following,
    evaluate_controllers,
    levers,
    nominal,
)
from industrialtwin_ml.twin.lab import what_if
from industrialtwin_ml.twin.optimize import Weights, optimize
from industrialtwin_ml.twin.recommend import recommendations
from industrialtwin_ml.twin.whatif import (
    AbnormalCondition,
    OperatingPoint,
    TwinInputError,
    controls,
    expected_output,
)
from sqlalchemy import select

from app.api.access import Access, AccessDep, scoped_asset
from app.api.deps import SessionDep
from app.auth.permissions import Permission
from app.ml.twin import (
    SIMULATED_NOTE,
    MachineContext,
    TwinService,
    TwinUnavailableError,
    run_in_thread,
)
from app.models import Asset, SimulationRun
from app.schemas.simulation import (
    MachineParameters,
    OperatingPointIn,
    OptimizeRequest,
    OptimizeResult,
    Recommendations,
    RlReport,
    SimulationRunOut,
    SimulationRunSummary,
    TwinContext,
    WhatIfRequest,
    WhatIfResult,
)
from app.telemetry.runtime import RuntimeDep, TelemetryRuntime

router = APIRouter(prefix="/simulations", tags=["simulation lab"])


def _twin(runtime: TelemetryRuntime) -> TwinService:
    return runtime.twin


async def _context(
    session: SessionDep,
    access: Access,
    twin: TwinService,
    machine_id: uuid.UUID,
    *,
    run: bool = False,
) -> MachineContext:
    asset = await scoped_asset(session, access, machine_id)
    if run:
        access.require(Permission.SIMULATIONS_RUN, asset.site_id)
    try:
        return await twin.context(session, asset)
    except TwinUnavailableError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


def _point(p: OperatingPointIn) -> OperatingPoint:
    return OperatingPoint(p.load_pct, p.speed_pct, p.ambient_c)


def _context_out(
    ctx: MachineContext,
    current: OperatingPoint,
    health: float,
    *,
    overridden: bool,
    health_set: bool,
) -> TwinContext:
    return TwinContext(
        current=current.to_dict(),
        current_source="request" if overridden else ctx.current_source,
        reading_at=None if overridden else ctx.reading_at,
        start_health=health,
        health_source="request" if health_set else ctx.health_source,
        prediction_at=None if health_set else ctx.prediction_at,
    )


def _unprocessable(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


# --- parameters ----------------------------------------------------------------------------


@router.get("/machines/{machine_id}/parameters", response_model=MachineParameters)
async def machine_parameters(
    machine_id: uuid.UUID, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> MachineParameters:
    """What the twin can change for this machine, its nameplate data, and the operating
    point and health a simulation starts from (with where each came from)."""
    twin = _twin(runtime)
    ctx = await _context(session, access, twin, machine_id)
    spec = ctx.spec
    return MachineParameters(
        note=SIMULATED_NOTE,
        machine_id=ctx.asset.id,
        machine_tag=ctx.asset.tag,
        machine_type=spec.machine_type,
        speed_control=spec.speed_control,
        nameplate={
            "name": spec.name,
            "manufacturer": spec.manufacturer,
            "model": spec.model,
            "rated_power_kw": spec.rated_power_kw,
            "rated_rpm": spec.rated_rpm,
            "rated_pressure_bar": spec.rated_pressure_bar,
            "efficiency": spec.efficiency,
            "ambient_c": spec.ambient_c,
            "utilization_target": spec.utilization_target,
            "affinity_load": spec.affinity_load,
        },
        controls={**controls(spec), "levers": list(levers(spec))},
        context=_context_out(ctx, ctx.current, ctx.health, overridden=False, health_set=False),
        current_output_pct=round(100 * expected_output(spec, ctx.current), 2),
        rl_policy_available=twin.rl_report(ctx.asset.tag) is not None,
        model_available=twin.predictor() is not None,
    )


# --- what-if -------------------------------------------------------------------------------


def _what_if_headline(result: dict[str, Any]) -> dict[str, Any]:
    cmp = result["comparison"]
    return {
        "energy_kwh": cmp["energy_kwh"],
        "temperature_c_mean": cmp["temperature_c_mean"],
        "vibration_mm_s_mean": cmp["vibration_mm_s_mean"],
        "health_stress": cmp["health_stress"],
        "output_pct": cmp["output_pct"],
    }


@router.post("/what-if", response_model=WhatIfResult)
async def run_what_if(
    body: WhatIfRequest, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> WhatIfResult:
    """Simulate the machine at the current (or given) operating point and at a modified one,
    from the same steady state with the same noise, and compare the outcomes. Optionally
    inject an abnormal condition. Set ``save`` to keep the run for later comparison."""
    twin = _twin(runtime)
    ctx = await _context(session, access, twin, body.machine_id, run=True)
    baseline = _point(body.baseline) if body.baseline else ctx.current
    modified = _point(body.modified)
    health = body.start_health if body.start_health is not None else ctx.health
    condition = (
        AbnormalCondition(
            Scenario(body.condition.scenario), body.condition.intensity, body.condition.start_min
        )
        if body.condition
        else None
    )
    predictor = twin.predictor() if body.include_model_outlook else None
    try:
        result: dict[str, Any] = await run_in_thread(
            what_if,
            ctx.spec,
            baseline,
            modified,
            start_health=health,
            horizon_min=body.horizon_min,
            start=datetime.now(UTC),
            condition=condition,
            condition_applies_to=body.condition.applies_to if body.condition else "modified",
            predictor=predictor,
            seed=body.seed,
        )
    except TwinInputError as exc:
        raise _unprocessable(exc) from exc
    context = _context_out(
        ctx,
        baseline,
        health,
        overridden=body.baseline is not None,
        health_set=body.start_health is not None,
    )
    version = predictor.version if predictor else None
    run_id = None
    if body.save:
        run_id = await _save(
            session,
            ctx.asset,
            "what_if",
            body.name or f"What-if {ctx.asset.tag}",
            {**body.model_dump(mode="json"), "context": context.model_dump(mode="json")},
            result,
            version,
        )
    return WhatIfResult(
        note=SIMULATED_NOTE,
        machine_id=ctx.asset.id,
        machine_tag=ctx.asset.tag,
        context=context,
        horizon_min=body.horizon_min,
        result=result,
        model_version=version,
        run_id=run_id,
    )


# --- optimisation and recommendations ------------------------------------------------------


async def _optimize(
    ctx: MachineContext,
    twin: TwinService,
    *,
    current: OperatingPoint,
    health: float,
    demand_pct: float | None,
    weights: Weights,
    use_model: bool,
) -> tuple[float, dict[str, Any], str | None]:
    demand = (
        demand_pct if demand_pct is not None else round(100 * expected_output(ctx.spec, current), 2)
    )
    predictor = twin.predictor() if use_model else None
    try:
        result: dict[str, Any] = await run_in_thread(
            optimize,
            ctx.spec,
            current,
            start_health=health,
            demand_pct=demand,
            weights=weights,
            start=datetime.now(UTC),
            predictor=predictor,
        )
    except TwinInputError as exc:
        raise _unprocessable(exc) from exc
    return demand, result, predictor.version if predictor else None


@router.post("/optimize", response_model=OptimizeResult)
async def run_optimize(
    body: OptimizeRequest, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> OptimizeResult:
    """Search the operating points the twin allows for the best trade-off between energy,
    health stress, energy per unit of output and downtime risk, subject to meeting the
    demand inside every warning limit. Returns the Pareto front, the chosen point and
    explained recommendations (simulated; nothing is applied to the machine)."""
    twin = _twin(runtime)
    ctx = await _context(session, access, twin, body.machine_id, run=True)
    current = _point(body.current) if body.current else ctx.current
    health = body.start_health if body.start_health is not None else ctx.health
    try:
        weights = Weights(**body.weights.model_dump())
    except TwinInputError as exc:
        raise _unprocessable(exc) from exc
    demand, result, version = await _optimize(
        ctx,
        twin,
        current=current,
        health=health,
        demand_pct=body.demand_pct,
        weights=weights,
        use_model=body.use_model,
    )
    recs = recommendations(ctx.spec, result)
    context = _context_out(
        ctx,
        current,
        health,
        overridden=body.current is not None,
        health_set=body.start_health is not None,
    )
    run_id = None
    if body.save:
        run_id = await _save(
            session,
            ctx.asset,
            "optimization",
            body.name or f"Optimisation {ctx.asset.tag}",
            {
                **body.model_dump(mode="json"),
                "demand_pct": demand,
                "context": context.model_dump(mode="json"),
            },
            {**result, "recommendations": recs},
            version,
        )
    return OptimizeResult(
        note=SIMULATED_NOTE,
        machine_id=ctx.asset.id,
        machine_tag=ctx.asset.tag,
        context=context,
        demand_pct=demand,
        weights=body.weights,
        result=result,
        recommendations=recs,
        model_version=version,
        run_id=run_id,
    )


@router.get("/machines/{machine_id}/recommendations", response_model=Recommendations)
async def machine_recommendations(
    machine_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    runtime: RuntimeDep,
    demand_pct: Annotated[float | None, Query(gt=0, le=100)] = None,
) -> Recommendations:
    """Recommendations for the machine's current operating point with equal objective
    weights: keep it, or what to change, why, and the simulated effect."""
    twin = _twin(runtime)
    ctx = await _context(session, access, twin, machine_id)
    demand, result, version = await _optimize(
        ctx,
        twin,
        current=ctx.current,
        health=ctx.health,
        demand_pct=demand_pct,
        weights=Weights(),
        use_model=False,  # alarm proximity; see OptimizeRequest.use_model
    )
    return Recommendations(
        note=SIMULATED_NOTE,
        machine_id=ctx.asset.id,
        machine_tag=ctx.asset.tag,
        context=_context_out(ctx, ctx.current, ctx.health, overridden=False, health_set=False),
        demand_pct=demand,
        items=recommendations(ctx.spec, result),
        weighted_gain_pct=result.get("weighted_gain_pct"),
        model_version=version,
    )


# --- reinforcement learning ----------------------------------------------------------------


@router.get("/machines/{machine_id}/rl", response_model=RlReport)
async def rl_report(
    machine_id: uuid.UUID, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> RlReport:
    """The trained RL control agent's report: training settings and its measured evaluation
    against the conventional baselines on held-out simulated shifts."""
    twin = _twin(runtime)
    ctx = await _context(session, access, twin, machine_id)
    report = twin.rl_report(ctx.asset.tag)
    if report is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No RL policy trained for this machine (docker compose --profile ml run --rm "
            "rl-trainer)",
        )
    return RlReport(
        note=SIMULATED_NOTE, machine_id=ctx.asset.id, machine_tag=ctx.asset.tag, report=report
    )


@router.post("/machines/{machine_id}/rl/episode", response_model=RlReport)
async def rl_episode(
    machine_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    runtime: RuntimeDep,
    seed: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> RlReport:
    """Run the trained agent and both baselines on one simulated 8-hour shift (same demand
    profile and noise for all three) and return the traces and totals."""
    twin = _twin(runtime)
    ctx = await _context(session, access, twin, machine_id, run=True)
    policy = twin.rl_policy(ctx.asset.tag)
    if policy is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No RL policy trained for this machine")
    try:
        evaluation: dict[str, Any] = await run_in_thread(
            evaluate_controllers,
            ctx.spec,
            {
                "rl": policy.controller(),
                "demand_following": demand_following(),
                "nominal": nominal(),
            },
            [seed],
        )
    except ValueError as exc:  # a policy exported for another machine's levers
        raise _unprocessable(exc) from exc
    runs = {name: rs[0] for name, rs in evaluation["runs"].items()}
    return RlReport(
        note=SIMULATED_NOTE,
        machine_id=ctx.asset.id,
        machine_tag=ctx.asset.tag,
        report={"seed": seed, "runs": runs},
    )


# --- saved runs ----------------------------------------------------------------------------


async def _save(
    session: SessionDep,
    asset: Asset,
    kind: str,
    name: str,
    parameters: dict[str, Any],
    result: dict[str, Any],
    version: str | None,
) -> uuid.UUID:
    run = SimulationRun(
        asset_id=asset.id,
        kind=kind,
        name=name,
        parameters=parameters,
        result=result,
        model_version=version,
    )
    session.add(run)
    await session.commit()
    return run.id


def _headline(run: SimulationRun) -> dict[str, Any]:
    if run.kind == "what_if":
        return _what_if_headline(run.result)
    best = run.result.get("best") or {}
    return {
        "status": run.result.get("status"),
        "recommend_change": run.result.get("recommend_change"),
        "weighted_gain_pct": run.result.get("weighted_gain_pct"),
        "best_point": best.get("point"),
        "baseline_objectives": (run.result.get("baseline") or {}).get("objectives"),
        "best_objectives": best.get("objectives"),
    }


def _summary(run: SimulationRun, tag: str | None) -> SimulationRunSummary:
    return SimulationRunSummary(
        id=run.id,
        machine_id=run.asset_id,
        machine_tag=tag,
        kind=run.kind,
        name=run.name,
        created_at=run.created_at,
        model_version=run.model_version,
        headline=_headline(run),
    )


@router.get("/runs", response_model=list[SimulationRunSummary])
async def list_runs(
    session: SessionDep,
    access: AccessDep,
    machine_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[SimulationRunSummary]:
    """Saved runs, newest first."""
    query = (
        select(SimulationRun, Asset.tag)
        .join(Asset, Asset.id == SimulationRun.asset_id)
        .where(access.site_filter(Asset.site_id))
        .order_by(SimulationRun.created_at.desc())
        .limit(limit)
    )
    if machine_id is not None:
        query = query.where(SimulationRun.asset_id == machine_id)
    rows = (await session.execute(query)).all()
    return [_summary(run, tag) for run, tag in rows]


async def _run(
    session: SessionDep, access: Access, run_id: uuid.UUID
) -> tuple[SimulationRun, Asset]:
    run = await session.get(SimulationRun, run_id)
    asset = await session.get(Asset, run.asset_id) if run else None
    if run is None or asset is None or asset.site_id not in access.sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "SimulationRun not found")
    return run, asset


@router.get("/runs/{run_id}", response_model=SimulationRunOut)
async def get_run(run_id: uuid.UUID, session: SessionDep, access: AccessDep) -> SimulationRunOut:
    run, asset = await _run(session, access, run_id)
    return SimulationRunOut(
        **_summary(run, asset.tag if asset else None).model_dump(),
        parameters=run.parameters,
        result=run.result,
    )


@router.delete("/runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_run(run_id: uuid.UUID, session: SessionDep, access: AccessDep) -> Response:
    """Delete a saved simulation run (simulation data only; no telemetry is touched)."""
    run, asset = await _run(session, access, run_id)
    access.require(Permission.SIMULATIONS_RUN, asset.site_id)
    await session.delete(run)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
