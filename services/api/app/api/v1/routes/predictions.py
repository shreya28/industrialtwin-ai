"""Predictive maintenance: model outputs per machine, and the evaluation of the model itself.

Predictions come from the trained bundle in ``MODEL_DIR`` (see ``ml/``) and are stored as
history. Errors: 503 no trained model is available · 404 unknown machine or no prediction yet.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from industrialtwin_ml.config import RISK_HORIZON_H, RUL_CAP_H
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on

from app.api.access import Access, AccessDep, asset_site_ids, scoped_asset
from app.api.deps import SessionDep
from app.auth.permissions import Permission
from app.core.config import get_settings
from app.ml.service import PredictionService, PredictionsUnavailableError
from app.ml.views import to_out
from app.models import Asset, MachinePrediction, Site
from app.schemas.prediction import (
    FailureRisk,
    HealthAssessment,
    ModelInfo,
    PredictionOut,
    RunPredictionsRequest,
    RunPredictionsResult,
)
from app.telemetry.runtime import RuntimeDep, TelemetryRuntime

router = APIRouter(tags=["predictions"])

EVALUATION_NOTE = (
    "Metrics are measured on held-out synthetic run-to-failure histories produced by this "
    "project's simulator. They show the pipeline works on that data; they are not evidence "
    "of accuracy on real industrial equipment, which has not been validated."
)


def _service(runtime: TelemetryRuntime) -> PredictionService:
    return runtime.predictions


def _stale(p: MachinePrediction) -> bool:
    interval = timedelta(seconds=get_settings().prediction_interval_s)
    return datetime.now(UTC) - p.created_at > 3 * interval


async def _asset(session: SessionDep, access: Access, machine_id: uuid.UUID) -> Asset:
    return await scoped_asset(session, access, machine_id)


async def _latest(session: SessionDep, asset: Asset) -> MachinePrediction:
    latest = await session.scalar(
        select(MachinePrediction)
        .where(MachinePrediction.asset_id == asset.id)
        .order_by(MachinePrediction.created_at.desc())
        .limit(1)
    )
    if latest is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "No prediction for this machine yet (needs a trained model and at least "
            "30 minutes of recent readings)",
        )
    return latest


# --- model ------------------------------------------------------------------------------


@router.get("/models/current", response_model=ModelInfo)
async def current_model(runtime: RuntimeDep) -> ModelInfo:
    """The model in use and how it was evaluated: validation/test metrics for each
    candidate (Random Forest, XGBoost, Gradient Boosting) and simple baselines."""
    service = _service(runtime)
    model_status = service.status()
    if not model_status.available:
        return ModelInfo(
            available=False,
            version=None,
            detail=model_status.detail,
            evaluation_note=EVALUATION_NOTE,
        )
    return ModelInfo(
        available=True,
        version=model_status.version,
        evaluation_note=EVALUATION_NOTE,
        metadata=service.bundle_metadata(),
    )


# --- predictions ------------------------------------------------------------------------


@router.post("/predictions/run", response_model=RunPredictionsResult)
async def run_predictions(
    runtime: RuntimeDep,
    session: SessionDep,
    access: AccessDep,
    body: RunPredictionsRequest | None = None,
) -> RunPredictionsResult:
    """Predict now (instead of waiting for the periodic run) and store the results.
    Machines without at least 30 minutes of recent data are skipped. Deployment-wide, so
    platform admins only; the result lists the caller's machines."""
    access.require(Permission.PLATFORM_CONTROL)
    service = _service(runtime)
    try:
        made = await service.run(body.machine_ids if body else None)
        version = service.ensure_model().version
    except PredictionsUnavailableError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    tags = {m.asset_id: m.machine_id for m in runtime.registry.all()}
    sites = await asset_site_ids(session, {p.asset_id for p in made})
    mine = [p for p in made if sites.get(p.asset_id) in access.sites]
    return RunPredictionsResult(
        model_version=version,
        predicted=len(mine),
        items=[to_out(p, tags.get(p.asset_id)) for p in mine],
    )


@router.get("/predictions/latest", response_model=list[PredictionOut])
async def latest_predictions(
    session: SessionDep,
    access: AccessDep,
    factory_id: Annotated[str | None, Query(max_length=32)] = None,
    site_id: uuid.UUID | None = None,
) -> list[PredictionOut]:
    """The most recent prediction of every machine (machines never predicted are absent)."""
    query = (
        select(MachinePrediction, Asset.tag)
        .join(Asset, Asset.id == MachinePrediction.asset_id)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
        .ext(distinct_on(MachinePrediction.asset_id))
        .order_by(MachinePrediction.asset_id, MachinePrediction.created_at.desc())
    )
    if factory_id is not None:
        query = query.join(Site, Site.id == Asset.site_id).where(Site.code == factory_id)
    rows = (await session.execute(query)).all()
    return sorted((to_out(p, tag) for p, tag in rows), key=lambda o: o.machine_tag or "")


@router.get("/machines/{machine_id}/predictions", response_model=list[PredictionOut])
async def machine_predictions(
    machine_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    start: Annotated[datetime | None, Query(description="Inclusive. Default end - 24 h")] = None,
    end: Annotated[datetime | None, Query(description="Exclusive. Default now")] = None,
    limit: Annotated[int, Query(ge=1, le=5_000)] = 1_000,
) -> list[PredictionOut]:
    """Prediction history (oldest first)."""
    asset = await _asset(session, access, machine_id)
    end = end or datetime.now(UTC)
    start = start or end - timedelta(hours=24)
    if start >= end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start must be before end")
    rows = (
        await session.scalars(
            select(MachinePrediction)
            .where(
                MachinePrediction.asset_id == asset.id,
                MachinePrediction.created_at >= start,
                MachinePrediction.created_at < end,
            )
            .order_by(MachinePrediction.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [to_out(p, asset.tag) for p in reversed(rows)]


HealthStatus = Literal["healthy", "watch", "maintenance_soon", "maintenance_now"]


def assess(p: PredictionOut) -> tuple[HealthStatus, str]:
    """Plain-language assessment derived from the model outputs (rules, not another model)."""
    score = f"risk score {p.failure_risk:.2f}"
    if p.failure_risk_level == "high":
        rul = f" Estimated remaining life ~{p.rul_hours:.0f} h." if p.rul_hours is not None else ""
        return "maintenance_now", (
            f"High failure risk within {RISK_HORIZON_H} h ({score}).{rul} Schedule maintenance."
        )
    if p.failure_risk_level == "elevated" or (p.rul_hours is not None and p.rul_hours < 48):
        return "maintenance_soon", (
            f"Elevated failure risk within {RISK_HORIZON_H} h ({score}); "
            f"wear estimated at {p.degradation:.0%}. Plan maintenance."
        )
    if p.degradation >= 0.25:
        return "watch", f"Wear estimated at {p.degradation:.0%}; failure risk low ({score})."
    return "healthy", f"No sign of degradation; failure risk low ({score})."


@router.get("/machines/{machine_id}/health", response_model=HealthAssessment)
async def machine_health(
    machine_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> HealthAssessment:
    """Health assessment from the latest prediction."""
    asset = await _asset(session, access, machine_id)
    latest = await _latest(session, asset)
    out = to_out(latest, asset.tag)
    state, summary = assess(out)
    return HealthAssessment(
        machine_id=asset.id,
        machine_tag=asset.tag,
        health_score=round(100 * (1 - out.degradation), 1),
        status=state,
        summary=summary,
        prediction=out,
        stale=_stale(latest),
    )


@router.get("/machines/{machine_id}/failure-risk", response_model=FailureRisk)
async def machine_failure_risk(
    machine_id: uuid.UUID, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> FailureRisk:
    """Risk score (0..1, not a calibrated probability) for failure within 24 h."""
    asset = await _asset(session, access, machine_id)
    latest = await _latest(session, asset)
    try:
        risk_task = runtime.predictions.ensure_model().bundle["tasks"]["failure_risk"]
        threshold, early = risk_task["threshold"], risk_task["early_warning"]["threshold"]
    except PredictionsUnavailableError:
        threshold = early = None
    return FailureRisk(
        machine_id=asset.id,
        machine_tag=asset.tag,
        score=latest.failure_risk,
        level=latest.failure_risk_level,
        horizon_hours=RISK_HORIZON_H,
        decision_threshold=threshold,
        early_warning_threshold=early,
        rul_hours=latest.rul_hours,
        rul_capped=latest.rul_hours is not None and latest.rul_hours >= RUL_CAP_H - 0.05,
        created_at=latest.created_at,
        model_version=latest.model_version,
        stale=_stale(latest),
    )
