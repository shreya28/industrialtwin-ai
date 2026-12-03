"""Anomaly intelligence, drift and model versions (milestone 5).

Assessments are produced by the same cycle as the predictions (``POST /predictions/run``
or every ``PREDICTION_INTERVAL_S``); these routes read what it stored. Model promotion and
rollback act on the registry in ``MODEL_DIR`` and are refused unless the rules allow them.
"""

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from industrialtwin_ml import adapt, registry
from sqlalchemy import ColumnElement, func, or_, select

from app.api.access import Access, AccessDep, scoped_asset
from app.api.deps import SessionDep
from app.auth.permissions import Permission
from app.models import Asset, DriftEvent, MachineAnomaly
from app.schemas.intelligence import (
    AnomalyAssessmentOut,
    AnomalyEpisodeOut,
    AnomalySummary,
    DriftEventOut,
    MachineAnomaliesOut,
    ModelVersionOut,
    RegistryAction,
    RegistryOut,
    Severity,
    Status,
    TimelineBucket,
)
from app.telemetry.runtime import TelemetryRuntime, get_runtime

router = APIRouter(tags=["intelligence"])
RuntimeDep = Annotated[TelemetryRuntime, Depends(get_runtime)]

RULES = [
    "Candidates are written next to the champion but never served automatically.",
    "A candidate is compared with the champion on machine lives neither model trained on.",
    f"Promotion needs every gate: data validation, >= {adapt.MIN_EVALUATION_LIVES} new lives "
    f"(>= {adapt.MIN_EVALUATION_FAILED_LIVES} failed), MAE at most "
    f"{adapt.MAX_ERROR_INCREASE:.0%} worse per task, failure-risk ROC-AUC within "
    f"{adapt.MAX_ROC_AUC_DROP} of the champion and >= {adapt.MIN_ROC_AUC}, beats mean "
    f"baselines, anomaly false alarms <= {adapt.MAX_ANOMALY_FALSE_POSITIVE_RATE:.0%}.",
    "Rollback returns to the champion that the current one replaced.",
    "All evaluation is on synthetic simulator data.",
]


async def _tags(session: SessionDep, sites: frozenset[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Tags of the machines on these sites (the caller's machines)."""
    rows = await session.execute(select(Asset.id, Asset.tag).where(Asset.site_id.in_(sites)))
    return {a: t for a, t in rows.all()}


def _episode(ep: MachineAnomaly, tags: dict[uuid.UUID, str]) -> AnomalyEpisodeOut:
    out = AnomalyEpisodeOut.model_validate(ep)
    out.machine_tag = tags.get(ep.asset_id)
    return out


def _drift_visible(access: Access, tags: dict[uuid.UUID, str]) -> ColumnElement[bool]:
    """Drift on the caller's machines; model-wide drift (no machine) for platform admins."""
    mine = DriftEvent.asset_id.in_(tags)
    if access.can(Permission.PLATFORM_CONTROL):
        return or_(mine, DriftEvent.asset_id.is_(None))
    return mine


def _since(hours: int) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


# --- anomalies ------------------------------------------------------------------------------


@router.get("/anomalies", response_model=list[AnomalyEpisodeOut])
async def list_anomalies(
    session: SessionDep,
    access: AccessDep,
    machine_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
    severity: Severity | None = None,
    status_: Annotated[Status | None, Query(alias="status")] = None,
    hours: Annotated[int, Query(ge=1, le=24 * 30)] = 24,
    limit: Annotated[int, Query(ge=1, le=1_000)] = 200,
) -> list[AnomalyEpisodeOut]:
    """Anomaly episodes that started in the last ``hours``, newest first."""
    tags = await _tags(session, access.site_scope(site_id))
    query = select(MachineAnomaly).where(
        MachineAnomaly.started_at >= _since(hours), MachineAnomaly.asset_id.in_(tags)
    )
    if machine_id is not None:
        query = query.where(MachineAnomaly.asset_id == machine_id)
    if severity is not None:
        query = query.where(MachineAnomaly.severity == severity)
    if status_ is not None:
        query = query.where(MachineAnomaly.status == status_)
    rows = (
        await session.scalars(query.order_by(MachineAnomaly.started_at.desc()).limit(limit))
    ).all()
    return [_episode(ep, tags) for ep in rows]


@router.get("/anomalies/latest", response_model=list[AnomalyAssessmentOut])
async def latest_assessments(
    runtime: RuntimeDep, session: SessionDep, access: AccessDep, site_id: uuid.UUID | None = None
) -> list[AnomalyAssessmentOut]:
    """The latest assessment of every machine (from the last prediction cycle)."""
    mine = await _tags(session, access.site_scope(site_id))
    latest = runtime.predictions.intelligence.latest
    items = [v for k, v in latest.items() if k in mine]
    return sorted(
        (AnomalyAssessmentOut.model_validate(i) for i in items), key=lambda a: a.machine_tag
    )


@router.get("/anomalies/summary", response_model=AnomalySummary)
async def anomaly_summary(
    session: SessionDep,
    runtime: RuntimeDep,
    access: AccessDep,
    hours: Annotated[int, Query(ge=1, le=24 * 30)] = 24,
    site_id: uuid.UUID | None = None,
) -> AnomalySummary:
    since = _since(hours)
    tags = await _tags(session, access.site_scope(site_id))
    episodes = (
        await session.scalars(
            select(MachineAnomaly).where(
                MachineAnomaly.started_at >= since, MachineAnomaly.asset_id.in_(tags)
            )
        )
    ).all()
    drift = await session.scalar(
        select(func.count())
        .select_from(DriftEvent)
        .where(DriftEvent.detected_at >= since, _drift_visible(access, tags))
    )
    open_assets = {ep.asset_id for ep in episodes if ep.ended_at is None}
    open_assets |= set(
        (
            await session.scalars(
                select(MachineAnomaly.asset_id).where(
                    MachineAnomaly.ended_at.is_(None), MachineAnomaly.asset_id.in_(tags)
                )
            )
        ).all()
    )
    bucket = timedelta(hours=1)
    start = since.replace(minute=0, second=0, microsecond=0)
    timeline = []
    t = start
    while t <= datetime.now(UTC):
        inside = [ep for ep in episodes if t <= ep.started_at < t + bucket]
        timeline.append(
            TimelineBucket(
                start=t,
                warning=sum(ep.severity == "warning" for ep in inside),
                critical=sum(ep.severity == "critical" for ep in inside),
                alerts=sum(ep.alert for ep in inside),
            )
        )
        t += bucket
    try:
        layer = runtime.predictions.ensure_model().has_anomaly_layer
    except Exception:
        layer = False
    return AnomalySummary(
        hours=hours,
        total=len(episodes),
        critical=sum(ep.severity == "critical" for ep in episodes),
        warning=sum(ep.severity == "warning" for ep in episodes),
        alerts=sum(ep.alert for ep in episodes),
        unseen_patterns=sum(ep.status == "unseen_pattern" for ep in episodes),
        out_of_distribution=sum(bool(ep.guard and ep.guard.get("outside")) for ep in episodes),
        unusual_machines=sorted(tags.get(a, str(a)) for a in open_assets),
        drift_events=int(drift or 0),
        by_category=dict(Counter(ep.category for ep in episodes)),
        by_status=dict(Counter(ep.status for ep in episodes)),
        timeline=timeline,
        layer_available=layer,
    )


@router.get("/machines/{machine_id}/anomalies", response_model=MachineAnomaliesOut)
async def machine_anomalies(
    machine_id: uuid.UUID,
    session: SessionDep,
    runtime: RuntimeDep,
    access: AccessDep,
    hours: Annotated[int, Query(ge=1, le=24 * 30)] = 24,
) -> MachineAnomaliesOut:
    asset = await scoped_asset(session, access, machine_id)
    rows = (
        await session.scalars(
            select(MachineAnomaly)
            .where(
                MachineAnomaly.asset_id == machine_id, MachineAnomaly.started_at >= _since(hours)
            )
            .order_by(MachineAnomaly.started_at.desc())
            .limit(200)
        )
    ).all()
    latest = runtime.predictions.intelligence.latest.get(machine_id)
    return MachineAnomaliesOut(
        latest=AnomalyAssessmentOut.model_validate(latest) if latest else None,
        episodes=[_episode(ep, {asset.id: asset.tag}) for ep in rows],
    )


# --- drift ----------------------------------------------------------------------------------


@router.get("/drift/events", response_model=list[DriftEventOut])
async def drift_events(
    session: SessionDep,
    access: AccessDep,
    machine_id: uuid.UUID | None = None,
    kind: Annotated[str | None, Query(max_length=32)] = None,
    hours: Annotated[int, Query(ge=1, le=24 * 30)] = 24,
    limit: Annotated[int, Query(ge=1, le=1_000)] = 200,
) -> list[DriftEventOut]:
    tags = await _tags(session, access.site_ids)
    query = select(DriftEvent).where(
        DriftEvent.detected_at >= _since(hours), _drift_visible(access, tags)
    )
    if machine_id is not None:
        query = query.where(DriftEvent.asset_id == machine_id)
    if kind is not None:
        query = query.where(DriftEvent.kind == kind)
    rows = (await session.scalars(query.order_by(DriftEvent.detected_at.desc()).limit(limit))).all()
    out = []
    for ev in rows:
        item = DriftEventOut.model_validate(ev)
        item.machine_tag = tags.get(ev.asset_id) if ev.asset_id else None
        out.append(item)
    return out


# --- model versions -------------------------------------------------------------------------


def _model_dir(runtime: TelemetryRuntime) -> Path:
    return runtime.predictions.model_dir


def _registry_out(runtime: TelemetryRuntime) -> RegistryOut:
    reg = registry.load(_model_dir(runtime))
    served = runtime.predictions.status().version
    versions = sorted(
        (ModelVersionOut.model_validate(v) for v in reg["versions"].values()),
        key=lambda v: v.version,
        reverse=True,
    )
    return RegistryOut(
        champion=reg["champion"],
        served=served,
        versions=versions,
        history=list(reversed(reg["history"])),
        rules=RULES,
    )


@router.get("/models", response_model=RegistryOut)
async def model_versions(runtime: RuntimeDep) -> RegistryOut:
    """Champion, candidates (with their gate reports) and the promotion/rollback history."""
    return _registry_out(runtime)


@router.post("/models/{version}/promote", response_model=RegistryOut)
async def promote_model(
    version: str, body: RegistryAction, runtime: RuntimeDep, access: AccessDep
) -> RegistryOut:
    access.require(Permission.PLATFORM_CONTROL)
    """Serve a candidate that passed every evaluation gate (409 otherwise)."""
    try:
        registry.promote(_model_dir(runtime), version, body.reason)
    except registry.RegistryError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    runtime.predictions.ensure_model()  # load the new champion now
    return _registry_out(runtime)


@router.post("/models/rollback", response_model=RegistryOut)
async def rollback_model(
    body: RegistryAction, runtime: RuntimeDep, access: AccessDep
) -> RegistryOut:
    access.require(Permission.PLATFORM_CONTROL)
    """Return to the previous champion (409 when there is none)."""
    try:
        registry.rollback(_model_dir(runtime), body.reason)
    except registry.RegistryError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    runtime.predictions.ensure_model()
    return _registry_out(runtime)
