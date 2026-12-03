"""Analytics (milestone 9): energy, operations, insights, recommendations, optimisation
comparison and reports.

Every view resolves the same filters (``start``, ``end``, ``site_id``, ``machine_type``,
``machine_id``, ``granularity``) within the caller's sites; a site or machine outside them is a
404. Figures come from 15-minute rollups of the stored readings (see docs/ANALYTICS.md for
every formula and limitation). CSV exports are built from the same response objects as the
JSON, so their values match the dashboard.

Errors: 404 site/machine/recommendation not visible · 403 role lacks the permission ·
409 invalid status change or archived site · 422 range too long or invalid.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import Select, func, select, text

from app.analytics.energy import energy_report, scope_out
from app.analytics.export import (
    energy_csv,
    operations_csv,
    recommendations_csv,
    report_csv,
)
from app.analytics.insights import analyse
from app.analytics.metrics import collect
from app.analytics.operations import operations_report
from app.analytics.optimization import compare
from app.analytics.recommendations import (
    TRANSITIONS,
    WORK_ORDER_PRIORITY,
    generate,
    ordering,
    to_out,
)
from app.analytics.rollup import freshness
from app.analytics.scope import Filters, FiltersDep, resolve
from app.api.access import AccessDep
from app.api.actor import ActorDep, actor_id
from app.api.deps import PaginationDep, SessionDep, paginate
from app.api.v1.routes.work_orders import create_work_order
from app.auth.permissions import Permission
from app.models import Asset, Site
from app.models.analytics import (
    OPEN_RECOMMENDATION_STATUSES,
    ROLLUP_MINUTES,
    Recommendation,
    RecommendationStatus,
)
from app.operations.audit import audit
from app.schemas.analytics import (
    AnalyticsReport,
    AnalyticsStatus,
    EnergyReport,
    GenerateResult,
    InsightsReport,
    MachineRef,
    OperationsReport,
    OptimizationIn,
    OptimizationReport,
    RecommendationOut,
    RecommendationStatusIn,
)
from app.schemas.common import Page
from app.schemas.operations import WorkOrderCreate
from app.telemetry.runtime import RuntimeDep

router = APIRouter(prefix="/analytics", tags=["analytics"])

MachineLimit = Annotated[int, Query(ge=1, le=500)]
BaselineDays = Annotated[int, Query(ge=7, le=90, description="Days before the range")]
REPORT_RECOMMENDATIONS = 200


def _csv(body: str, name: str) -> Response:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%MZ")
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}-{stamp}.csv"'},
    )


@router.get("/status", response_model=AnalyticsStatus)
async def analytics_status(session: SessionDep, access: AccessDep) -> AnalyticsStatus:
    """How current the rollups are."""
    through = await freshness(session)
    machines = await session.scalar(
        text(
            "SELECT count(DISTINCT r.asset_id) FROM machine_rollups r "
            "JOIN assets a ON a.id = r.asset_id WHERE a.site_id = ANY(:sites)"
        ),
        {"sites": list(access.site_ids)},
    )
    return AnalyticsStatus(
        rollup_minutes=ROLLUP_MINUTES,
        data_through=through,
        last_run_at=through,
        machines_with_data=machines or 0,
    )


@router.get("/machines", response_model=list[MachineRef])
async def scope_machines(f: FiltersDep, session: SessionDep, access: AccessDep) -> list[MachineRef]:
    """The machines the filters select (for pickers); no figures are computed."""
    scope = await resolve(session, access, f)
    return [
        MachineRef(
            machine_id=m.id,
            tag=m.tag,
            name=m.name,
            machine_type=m.machine_type,
            site_id=m.site_id,
            site_code=m.site_code,
        )
        for m in scope.machines
    ]


@router.get("/energy", response_model=EnergyReport)
async def energy(f: FiltersDep, session: SessionDep, access: AccessDep) -> EnergyReport:
    """Energy by period, site and machine, the hourly load profile and peak hours."""
    scope = await resolve(session, access, f)
    return await energy_report(session, scope, await collect(session, scope))


@router.get("/energy.csv", response_class=Response)
async def energy_export(f: FiltersDep, session: SessionDep, access: AccessDep) -> Response:
    scope = await resolve(session, access, f)
    rep = await energy_report(session, scope, await collect(session, scope))
    return _csv(energy_csv(rep), "energy")


@router.get("/operations", response_model=OperationsReport)
async def operations(
    f: FiltersDep,
    session: SessionDep,
    access: AccessDep,
    limit: MachineLimit = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OperationsReport:
    """Availability, utilisation, downtime, health trend and reliability (MTBF/MTTR when
    there is enough history). ``by_machine`` is paginated with ``limit``/``offset``."""
    scope = await resolve(session, access, f)
    data = await collect(session, scope)
    return await operations_report(session, scope, data, limit=limit, offset=offset)


@router.get("/operations.csv", response_class=Response)
async def operations_export(f: FiltersDep, session: SessionDep, access: AccessDep) -> Response:
    scope = await resolve(session, access, f)
    data = await collect(session, scope)
    rep = await operations_report(session, scope, data, limit=len(scope.machines) or 1)
    return _csv(operations_csv(rep), "operations")


@router.get("/insights", response_model=InsightsReport)
async def insights(
    f: FiltersDep, session: SessionDep, access: AccessDep, baseline_days: BaselineDays = 14
) -> InsightsReport:
    """Energy, availability, abnormal-state, health and anomaly patterns compared with the
    ``baseline_days`` before the range, each with why it was flagged."""
    scope = await resolve(session, access, f)
    data = await collect(session, scope)
    return await analyse(session, scope, data, baseline_days=baseline_days)


# --- recommendations ---------------------------------------------------------------------------


def _recommendation_query(
    access: AccessDep,
    statuses: list[RecommendationStatus],
    site_id: uuid.UUID | None,
    machine_id: list[uuid.UUID],
    kind: str | None,
) -> Select[Recommendation]:
    stmt = (
        select(Recommendation)
        .join(Asset, Asset.id == Recommendation.asset_id)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
        .order_by(*ordering())
    )
    if statuses:
        stmt = stmt.where(Recommendation.status.in_(statuses))
    if machine_id:
        stmt = stmt.where(Recommendation.asset_id.in_(machine_id))
    if kind:
        stmt = stmt.where(Recommendation.kind == kind)
    return stmt


StatusFilter = Annotated[list[RecommendationStatus] | None, Query(alias="status")]


@router.get("/recommendations", response_model=Page[RecommendationOut])
async def list_recommendations(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    status_: StatusFilter = None,
    site_id: uuid.UUID | None = None,
    machine_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    kind: str | None = None,
) -> Page[RecommendationOut]:
    """Recommendations, open ones first by priority."""
    stmt = _recommendation_query(access, status_ or [], site_id, machine_id or [], kind)
    rows, total = await paginate(session, stmt, page)
    return Page(
        items=await to_out(session, rows), total=total, limit=page.limit, offset=page.offset
    )


@router.get("/recommendations.csv", response_class=Response)
async def export_recommendations(
    session: SessionDep,
    access: AccessDep,
    status_: StatusFilter = None,
    site_id: uuid.UUID | None = None,
    machine_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    kind: str | None = None,
) -> Response:
    stmt = _recommendation_query(access, status_ or [], site_id, machine_id or [], kind)
    rows = list(await session.scalars(stmt.limit(5_000)))
    return _csv(recommendations_csv(await to_out(session, rows)), "recommendations")


@router.post("/recommendations/generate", response_model=GenerateResult)
async def generate_recommendations(
    session: SessionDep, access: AccessDep, site_id: uuid.UUID | None = None
) -> GenerateResult:
    """Analyse the last 7 days now (the background job also does this periodically)."""
    site_ids = sorted(access.site_scope(site_id))
    site_ids = [s for s in site_ids if not access.sites[s].archived]
    for sid in site_ids:
        access.require(Permission.RECOMMENDATIONS_MANAGE, sid)
    if not site_ids:
        return GenerateResult(created=0, updated=0, completed=0, insights=0)
    sites = list(await session.scalars(select(Site).where(Site.id.in_(site_ids))))
    stats = await generate(session, sites)
    await session.commit()
    return GenerateResult(**stats.__dict__)


async def _recommendation(
    session: SessionDep, access: AccessDep, rec_id: uuid.UUID
) -> tuple[Recommendation, Asset]:
    row = (
        await session.execute(
            select(Recommendation, Asset)
            .join(Asset, Asset.id == Recommendation.asset_id)
            .where(Recommendation.id == rec_id)
            .with_for_update(of=Recommendation)
        )
    ).first()
    if row is None or row[1].site_id not in access.sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    return row[0], row[1]


@router.get("/recommendations/{rec_id}", response_model=RecommendationOut)
async def get_recommendation(
    rec_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> RecommendationOut:
    rec, _ = await _recommendation(session, access, rec_id)
    return (await to_out(session, [rec]))[0]


@router.post("/recommendations/{rec_id}/status", response_model=RecommendationOut)
async def change_recommendation_status(
    rec_id: uuid.UUID,
    body: RecommendationStatusIn,
    session: SessionDep,
    access: AccessDep,
    actor: ActorDep,
    runtime: RuntimeDep,
) -> RecommendationOut:
    """new → accepted | rejected; accepted → completed | rejected. Accepting can open a
    work order (needs ``work_orders.manage``); completing that work order later completes the
    recommendation automatically."""
    rec, asset = await _recommendation(session, access, rec_id)
    access.require(Permission.RECOMMENDATIONS_MANAGE, asset.site_id)
    access.require_writable(asset.site_id)
    old = rec.status
    if body.status not in TRANSITIONS[old]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A {old.value} recommendation cannot become {body.status.value}",
        )
    if body.create_work_order and body.status is not RecommendationStatus.ACCEPTED:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "create_work_order is only valid when accepting"
        )
    if body.create_work_order:
        access.require(Permission.WORK_ORDERS_MANAGE, asset.site_id)
    now = datetime.now(UTC)
    rec.status = body.status
    rec.status_note = body.note
    rec.decided_by_id = actor_id(actor)
    rec.decided_at = now
    if body.status is RecommendationStatus.COMPLETED:
        rec.completed_at = now
    audit(
        session,
        action=f"recommendation.{body.status.value}",
        entity_type="recommendation",
        entity_id=rec.id,
        actor_id=actor_id(actor),
        site_id=asset.site_id,
        number=rec.number,
        machine=asset.tag,
        from_status=old.value,
        to_status=body.status.value,
        note=body.note,
    )
    if body.create_work_order:
        # The existing work-order flow (permissions, audit, notifications) commits both.
        wo = await create_work_order(
            WorkOrderCreate(
                asset_id=asset.id,
                title=rec.title[:200],
                issue=rec.rationale,
                recommended_action=rec.action,
                priority=WORK_ORDER_PRIORITY.get(rec.severity, WORK_ORDER_PRIORITY["warning"]),
                incident_id=rec.incident_id,
                recommendation_key=f"analytics:AR-{rec.number}",
                evidence={
                    "recommendation": f"AR-{rec.number}",
                    "kind": rec.kind,
                    "impact": rec.impact_detail,
                    **{k: v for k, v in rec.evidence.items() if not isinstance(v, (dict, list))},
                },
            ),
            session,
            actor,
            access,
            runtime,
        )
        rec = await session.get_one(Recommendation, rec_id)
        rec.work_order_id = wo.id
    await session.commit()
    await session.refresh(rec)
    return (await to_out(session, [rec]))[0]


# --- optimisation comparison -------------------------------------------------------------------


@router.post("/optimization", response_model=OptimizationReport)
async def optimization(
    body: OptimizationIn, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> OptimizationReport:
    """Baseline vs optimised (simulated) operating points for up to 12 machines, reusing the
    simulation lab's optimiser, beside measured average power over the range. Nothing is
    applied to any machine."""
    if not body.machine_ids and body.site_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose a site or up to 12 machines"
        )
    f = Filters(
        start=body.start,
        end=body.end,
        site_id=[body.site_id] if body.site_id else [],
        machine_type=[],
        machine_id=body.machine_ids,
        granularity=None,
        include_archived=False,
    )
    scope = await resolve(session, access, f)
    data = await collect(session, scope)
    return await compare(session, access, runtime, scope, data, body.weights)


# --- report ------------------------------------------------------------------------------------


async def _report(
    f: Filters, session: SessionDep, access: AccessDep, baseline_days: int
) -> AnalyticsReport:
    scope = await resolve(session, access, f)
    data = await collect(session, scope)
    stmt = (
        select(Recommendation)
        .where(
            Recommendation.asset_id.in_(scope.ids),
            Recommendation.status.in_(OPEN_RECOMMENDATION_STATUSES),
        )
        .order_by(*ordering())
    )
    total = await session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    recs = list(await session.scalars(stmt.limit(REPORT_RECOMMENDATIONS)))
    return AnalyticsReport(
        generated_at=datetime.now(UTC),
        scope=scope_out(scope, data),
        energy=await energy_report(session, scope, data),
        operations=await operations_report(session, scope, data, limit=len(scope.machines) or 1),
        insights=await analyse(session, scope, data, baseline_days=baseline_days),
        recommendations=await to_out(session, recs),
        recommendations_total=total or 0,
    )


@router.get("/report", response_model=AnalyticsReport)
async def report(
    f: FiltersDep, session: SessionDep, access: AccessDep, baseline_days: BaselineDays = 14
) -> AnalyticsReport:
    """Everything for the selected range, sites and machines in one response (the printable
    report renders this)."""
    return await _report(f, session, access, baseline_days)


@router.get("/report.csv", response_class=Response)
async def report_export(
    f: FiltersDep, session: SessionDep, access: AccessDep, baseline_days: BaselineDays = 14
) -> Response:
    return _csv(report_csv(await _report(f, session, access, baseline_days)), "analytics-report")
