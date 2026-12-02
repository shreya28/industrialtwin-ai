"""Operational overview (milestone 7): alert/incident/work-order counts, machine-wise
history and a per-machine maintenance timeline."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.api.access import AccessDep, scoped_asset
from app.api.deps import PaginationDep, SessionDep
from app.models import Asset
from app.models.operations import (
    SEVERITY_RANK,
    Alert,
    AlertSeverity,
    AlertStatus,
    Incident,
    IncidentEvent,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderStatus,
)
from app.operations.engine import load_facts
from app.operations.lifecycle import (
    OPEN_INCIDENT_STATUSES,
    OPEN_WORK_ORDER_STATUSES,
    transition_label,
)
from app.schemas.common import Page
from app.schemas.operations import MachineOperations, OperationsSummary, TimelineItem
from app.telemetry.runtime import RuntimeDep

router = APIRouter(prefix="/operations", tags=["operations"])


@router.get("/summary", response_model=OperationsSummary)
async def summary(
    session: SessionDep,
    runtime: RuntimeDep,
    access: AccessDep,
    site_id: Annotated[uuid.UUID | None, Query(description="One site (default: all yours)")] = None,
) -> OperationsSummary:
    now = datetime.now(UTC)
    machines_q = select(Asset.id).where(Asset.site_id.in_(access.site_scope(site_id)))
    by_sev = dict(
        (sev, n)
        for sev, n in await session.execute(
            select(Alert.severity, func.count())
            .where(Alert.status != AlertStatus.RESOLVED, Alert.asset_id.in_(machines_q))
            .group_by(Alert.severity)
        )
    )
    unack = await session.scalar(
        select(func.count())
        .select_from(Alert)
        .where(Alert.status == AlertStatus.ACTIVE, Alert.asset_id.in_(machines_q))
    )
    by_status = dict(
        (st, n)
        for st, n in await session.execute(
            select(Incident.status, func.count())
            .where(Incident.status.in_(OPEN_INCIDENT_STATUSES), Incident.asset_id.in_(machines_q))
            .group_by(Incident.status)
        )
    )
    critical_incidents = await session.scalar(
        select(func.count())
        .select_from(Incident)
        .where(
            Incident.status.in_(OPEN_INCIDENT_STATUSES),
            Incident.severity == AlertSeverity.CRITICAL,
            Incident.asset_id.in_(machines_q),
        )
    )
    wo_status = dict(
        (st, n)
        for st, n in await session.execute(
            select(WorkOrder.status, func.count())
            .where(
                WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES), WorkOrder.asset_id.in_(machines_q)
            )
            .group_by(WorkOrder.status)
        )
    )
    overdue = await session.scalar(
        select(func.count())
        .select_from(WorkOrder)
        .where(
            WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES),
            WorkOrder.due_at < now,
            WorkOrder.asset_id.in_(machines_q),
        )
    )
    mine = set(await session.scalars(machines_q))
    facts, _, _ = await load_facts(session, now, runtime.alerts.prediction_max_age)
    facts = [m for m in facts if m.asset_id in mine]
    return OperationsSummary(
        active_alerts={s.value: by_sev.get(s, 0) for s in AlertSeverity},
        active_alerts_total=sum(by_sev.values()),
        unacknowledged_alerts=unack or 0,
        open_incidents={s.value: by_status.get(s, 0) for s in OPEN_INCIDENT_STATUSES},
        open_incidents_total=sum(by_status.values()),
        unresolved_critical=by_sev.get(AlertSeverity.CRITICAL, 0) + (critical_incidents or 0),
        work_orders={s.value: wo_status.get(s, 0) for s in OPEN_WORK_ORDER_STATUSES},
        overdue_work_orders=overdue or 0,
        engine_last_run_at=runtime.alerts.last_run_at,
        simulated=bool(facts) and all(m.simulated for m in facts),
    )


@router.get("/machines", response_model=Page[MachineOperations])
async def machine_history(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    site_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Search tag or name")] = None,
    with_activity: bool = Query(False, description="Only machines with any alert/incident/WO"),
    sort: Literal[
        "tag", "active_alerts", "incidents_total", "work_orders_open", "severity"
    ] = "tag",
    order: Literal["asc", "desc"] = "asc",
) -> Page[MachineOperations]:
    """Machine-wise alert, incident and maintenance history. Machine counts are small (one
    plant), so aggregation is per query and sorting happens in memory."""
    stmt = (
        select(Asset.id, Asset.tag, Asset.name)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
        .order_by(Asset.tag)
    )
    if q:
        stmt = stmt.where(or_(Asset.tag.ilike(f"%{q}%"), Asset.name.ilike(f"%{q}%")))
    assets = list(await session.execute(stmt))

    active: dict[uuid.UUID, list[AlertSeverity]] = {}
    for aid, sev in await session.execute(
        select(Alert.asset_id, Alert.severity).where(Alert.status != AlertStatus.RESOLVED)
    ):
        active.setdefault(aid, []).append(sev)
    inc = {
        aid: (total, open_, last)
        for aid, total, open_, last in await session.execute(
            select(
                Incident.asset_id,
                func.count(),
                func.count().filter(Incident.status.in_(OPEN_INCIDENT_STATUSES)),
                func.max(Incident.opened_at),
            ).group_by(Incident.asset_id)
        )
    }
    wo = {
        aid: (open_, done, last)
        for aid, open_, done, last in await session.execute(
            select(
                WorkOrder.asset_id,
                func.count().filter(WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES)),
                func.count().filter(WorkOrder.status == WorkOrderStatus.COMPLETED),
                func.max(WorkOrder.completed_at),
            ).group_by(WorkOrder.asset_id)
        )
    }
    rows: list[MachineOperations] = []
    for aid, tag, name in assets:
        sevs = active.get(aid, [])
        i_total, i_open, i_last = inc.get(aid, (0, 0, None))
        w_open, w_done, w_last = wo.get(aid, (0, 0, None))
        if with_activity and not (sevs or i_total or w_open or w_done):
            continue
        rows.append(
            MachineOperations(
                asset_id=aid,
                machine_tag=tag,
                machine_name=name,
                active_alerts=len(sevs),
                worst_active_severity=max(sevs, key=lambda s: SEVERITY_RANK[s]) if sevs else None,
                incidents_total=i_total,
                incidents_open=i_open,
                last_incident_at=i_last,
                work_orders_open=w_open,
                maintenance_completed=w_done,
                last_maintenance_at=w_last,
            )
        )

    def key(r: MachineOperations) -> tuple[int | str, str]:
        if sort == "tag":
            return (r.machine_tag, r.machine_tag)
        if sort == "severity":
            rank = SEVERITY_RANK[r.worst_active_severity] if r.worst_active_severity else -1
            return (rank, r.machine_tag)
        return (getattr(r, sort), r.machine_tag)

    rows.sort(key=key, reverse=order == "desc")
    return Page(
        items=rows[page.offset : page.offset + page.limit],
        total=len(rows),
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/machines/{machine_id}/timeline", response_model=Page[TimelineItem])
async def machine_timeline(
    machine_id: uuid.UUID, session: SessionDep, access: AccessDep, page: PaginationDep
) -> Page[TimelineItem]:
    """Everything that happened operationally on one machine, newest first: alerts raised
    and resolved, incidents opened and their status changes, work orders and theirs."""
    asset = await scoped_asset(session, access, machine_id)
    items: list[TimelineItem] = []

    for a in await session.scalars(select(Alert).where(Alert.asset_id == asset.id)):
        link = f"/operations?tab=alerts&alert={a.id}"
        items.append(
            TimelineItem(
                at=a.first_seen_at,
                kind="alert_raised",
                title=a.title,
                detail=a.description,
                severity=a.peak_severity,
                status=a.status.value,
                entity_type="alert",
                entity_id=a.id,
                link=link,
            )
        )
        if a.resolved_at is not None:
            items.append(
                TimelineItem(
                    at=a.resolved_at,
                    kind="alert_resolved",
                    title=f"Resolved: {a.title}",
                    detail=a.resolution,
                    severity=a.severity,
                    status=AlertStatus.RESOLVED.value,
                    entity_type="alert",
                    entity_id=a.id,
                    link=link,
                )
            )

    incidents = {
        i.id: i
        for i in await session.scalars(select(Incident).where(Incident.asset_id == asset.id))
    }
    for i in incidents.values():
        items.append(
            TimelineItem(
                at=i.opened_at,
                kind="incident_opened",
                title=f"INC-{i.number} opened: {i.title}",
                detail=i.description or None,
                severity=i.severity,
                status=i.status.value,
                entity_type="incident",
                entity_id=i.id,
                link=f"/incidents/{i.id}",
            )
        )
    if incidents:
        for e in await session.scalars(
            select(IncidentEvent).where(
                IncidentEvent.incident_id.in_(incidents),
                IncidentEvent.kind.in_(("status_changed", "reopened")),
            )
        ):
            i = incidents[e.incident_id]
            items.append(
                TimelineItem(
                    at=e.at,
                    kind="incident_status",
                    title=f"INC-{i.number} {transition_label(e.from_status, e.to_status)}",
                    detail=e.note,
                    severity=i.severity,
                    status=e.to_status,
                    entity_type="incident",
                    entity_id=i.id,
                    link=f"/incidents/{i.id}",
                )
            )

    orders = {
        w.id: w
        for w in await session.scalars(select(WorkOrder).where(WorkOrder.asset_id == asset.id))
    }
    for w in orders.values():
        items.append(
            TimelineItem(
                at=w.created_at,
                kind="work_order_created",
                title=f"WO-{w.number} created: {w.title}",
                detail=w.recommended_action,
                severity=None,
                status=w.status.value,
                entity_type="work_order",
                entity_id=w.id,
                link=f"/maintenance/{w.id}",
            )
        )
    if orders:
        for we in await session.scalars(
            select(WorkOrderEvent).where(
                WorkOrderEvent.work_order_id.in_(orders), WorkOrderEvent.kind == "status_changed"
            )
        ):
            w = orders[we.work_order_id]
            items.append(
                TimelineItem(
                    at=we.at,
                    kind="work_order_status",
                    title=f"WO-{w.number} {transition_label(we.from_status, we.to_status)}",
                    detail=we.note,
                    severity=None,
                    status=we.to_status,
                    entity_type="work_order",
                    entity_id=w.id,
                    link=f"/maintenance/{w.id}",
                )
            )

    items.sort(key=lambda t: (t.at, t.kind), reverse=True)
    return Page(
        items=items[page.offset : page.offset + page.limit],
        total=len(items),
        limit=page.limit,
        offset=page.offset,
    )
