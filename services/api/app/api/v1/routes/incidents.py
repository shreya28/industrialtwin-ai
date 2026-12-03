"""Incidents (milestone 7): open -> acknowledged -> investigating -> resolved -> closed,
with assignment, notes and a full timeline."""

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import ColumnElement, case, or_, select

from app.api.access import Access, AccessDep, check_assignee, scoped_asset, scoped_record
from app.api.actor import ActorDep, actor_id
from app.api.deps import PaginationDep, SessionDep, paginate
from app.auth.permissions import Permission
from app.models import Asset
from app.models.operations import (
    Alert,
    AlertSeverity,
    Incident,
    IncidentEvent,
    IncidentStatus,
    WorkOrder,
)
from app.operations import incidents as ops
from app.operations.audit import audit
from app.operations.lifecycle import OPEN_INCIDENT_STATUSES
from app.operations.views import (
    alert_views,
    event_views,
    incident_summaries,
    machines,
    users,
)
from app.schemas.common import Page
from app.schemas.operations import (
    AssignBody,
    IncidentCreate,
    IncidentDetail,
    IncidentStatusChange,
    IncidentSummary,
    IncidentUpdate,
    NoteBody,
    WorkOrderRef,
)
from app.telemetry.runtime import RuntimeDep

router = APIRouter(prefix="/incidents", tags=["incidents"])

SEVERITY_ORDER = case(
    {s.value: i for i, s in enumerate(AlertSeverity)}, value=Incident.severity, else_=-1
)
SORTS = {
    "opened_at": Incident.opened_at,
    "number": Incident.number,
    "severity": SEVERITY_ORDER,
    "updated_at": Incident.updated_at,
}


@router.get("", response_model=Page[IncidentSummary])
async def list_incidents(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    site_id: uuid.UUID | None = None,
    status_: Annotated[list[IncidentStatus] | None, Query(alias="status")] = None,
    severity: Annotated[list[AlertSeverity] | None, Query()] = None,
    open_: Annotated[
        bool | None, Query(alias="open", description="Only open (true) or done")
    ] = None,
    machine_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    unassigned: bool = False,
    q: Annotated[str | None, Query(max_length=100, description="Search title or machine")] = None,
    sort: Literal["opened_at", "number", "severity", "updated_at"] = "opened_at",
    order: Literal["asc", "desc"] = "desc",
) -> Page[IncidentSummary]:
    col = SORTS[sort]
    stmt = (
        select(Incident)
        .join(Asset, Asset.id == Incident.asset_id)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
    )
    if status_:
        stmt = stmt.where(Incident.status.in_(status_))
    if severity:
        stmt = stmt.where(Incident.severity.in_(severity))
    if open_ is not None:
        cond = Incident.status.in_(OPEN_INCIDENT_STATUSES)
        stmt = stmt.where(cond if open_ else ~cond)
    if machine_id:
        stmt = stmt.where(Incident.asset_id == machine_id)
    if assignee_id:
        stmt = stmt.where(Incident.assignee_id == assignee_id)
    if unassigned:
        stmt = stmt.where(Incident.assignee_id.is_(None))
    if q:
        pattern = f"%{q}%"
        conds: list[ColumnElement[bool]] = [
            Incident.title.ilike(pattern),
            Asset.tag.ilike(pattern),
        ]
        digits = q.upper().removeprefix("INC-")
        if digits.isdigit():
            conds.append(Incident.number == int(digits))
        stmt = stmt.where(or_(*conds))
    stmt = stmt.order_by(col.desc() if order == "desc" else col.asc(), Incident.id)
    items, total = await paginate(session, stmt, page)
    return Page(
        items=await incident_summaries(session, items),
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


async def _detail(session: SessionDep, incident: Incident) -> IncidentDetail:
    await session.refresh(incident)  # server-side updated_at after a commit
    summary = (await incident_summaries(session, [incident]))[0]
    alerts = list(
        await session.scalars(
            select(Alert).where(Alert.incident_id == incident.id).order_by(Alert.first_seen_at)
        )
    )
    events = list(
        await session.scalars(
            select(IncidentEvent)
            .where(IncidentEvent.incident_id == incident.id)
            .order_by(IncidentEvent.at, IncidentEvent.id)
        )
    )
    orders = await session.scalars(
        select(WorkOrder).where(WorkOrder.incident_id == incident.id).order_by(WorkOrder.number)
    )
    refs = await users(session, [incident.created_by_id])
    names = await machines(session, [incident.asset_id])
    return IncidentDetail(
        **summary.model_dump(),
        description=incident.description,
        root_cause=incident.root_cause,
        resolution=incident.resolution,
        investigating_at=incident.investigating_at,
        created_by=refs.get(incident.created_by_id) if incident.created_by_id else None,
        machine_name=names.get(incident.asset_id, ("?", "?"))[1],
        alerts=await alert_views(session, alerts),
        events=await event_views(session, events),
        work_orders=[
            WorkOrderRef(
                id=w.id, number=w.number, title=w.title, status=w.status, priority=w.priority
            )
            for w in orders
        ],
    )


async def _incident(
    session: SessionDep, access: Access, incident_id: uuid.UUID, permission: Permission | None
) -> Incident:
    """An incident on one of the caller's sites (404 otherwise); with a permission, also
    checks the caller may change it and that the site is not archived."""
    incident, site_id = await scoped_record(session, access, Incident, incident_id, "Incident")
    if permission is not None:
        access.require(permission, site_id)
        access.require_writable(site_id)
    return incident


@router.post("", response_model=IncidentDetail, status_code=status.HTTP_201_CREATED)
async def create_incident(
    body: IncidentCreate,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
    runtime: RuntimeDep,
) -> IncidentDetail:
    alerts: list[Alert] = []
    for aid in dict.fromkeys(body.alert_ids):
        alert = await session.get(Alert, aid)
        asset = await session.get(Asset, alert.asset_id) if alert else None
        if alert is None or asset is None or asset.site_id not in access.sites:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, f"alert {aid} does not exist"
            )
        alerts.append(alert)
    asset_ids = {a.asset_id for a in alerts}
    if len(asset_ids) > 1:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "alerts belong to different machines"
        )
    asset_id = body.asset_id or (next(iter(asset_ids)) if asset_ids else None)
    if asset_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "asset_id or alert_ids is required"
        )
    if asset_ids and asset_id not in asset_ids:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "alerts belong to a different machine"
        )
    machine = await scoped_asset(session, access, asset_id)
    access.require(Permission.INCIDENTS_CREATE, machine.site_id)
    access.require_writable(machine.site_id)
    await check_assignee(
        session, access, body.assignee_id, machine.site_id, Permission.INCIDENTS_ASSIGN
    )
    incident, notes = await ops.create_incident(
        session,
        runtime.notifier,
        asset_id=asset_id,
        title=body.title,
        description=body.description,
        severity=body.severity,
        assignee_id=body.assignee_id,
        alerts=alerts,
        actor=actor,
    )
    await session.commit()
    await runtime.notifier.deliver(notes)
    return await _detail(session, incident)


@router.get("/{incident_id}", response_model=IncidentDetail)
async def get_incident(
    incident_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> IncidentDetail:
    return await _detail(session, await _incident(session, access, incident_id, None))


@router.patch("/{incident_id}", response_model=IncidentDetail)
async def update_incident(
    incident_id: uuid.UUID,
    body: IncidentUpdate,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
) -> IncidentDetail:
    incident = await _incident(session, access, incident_id, Permission.INCIDENTS_MANAGE)
    if incident.status == IncidentStatus.CLOSED:
        raise HTTPException(status.HTTP_409_CONFLICT, "incident is closed")
    changed: dict[str, Any] = {}
    for field, value in body.changes().items():
        old = getattr(incident, field)
        if old != value:
            changed[field] = (old, value)
            setattr(incident, field, value)
    if changed:
        ops.event(session, incident, "updated", actor, fields=sorted(changed))
        audit(
            session,
            action="incident.updated",
            entity_type="incident",
            entity_id=incident.id,
            actor_id=actor_id(actor),
            **changed,
        )
        await session.commit()
    return await _detail(session, incident)


@router.post("/{incident_id}/status", response_model=IncidentDetail)
async def change_incident_status(
    incident_id: uuid.UUID,
    body: IncidentStatusChange,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
    runtime: RuntimeDep,
) -> IncidentDetail:
    incident = await _incident(session, access, incident_id, Permission.INCIDENTS_MANAGE)
    notes = await ops.change_status(
        session,
        runtime.notifier,
        incident,
        body.status,
        actor,
        note=body.note,
        root_cause=body.root_cause,
        resolution=body.resolution,
    )
    await session.commit()
    await runtime.notifier.deliver(notes)
    return await _detail(session, incident)


@router.post("/{incident_id}/assign", response_model=IncidentDetail)
async def assign_incident(
    incident_id: uuid.UUID,
    body: AssignBody,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
    runtime: RuntimeDep,
) -> IncidentDetail:
    incident, site_id = await scoped_record(session, access, Incident, incident_id, "Incident")
    access.require_writable(site_id)
    if body.assignee_id is None or body.assignee_id != access.user.id:
        # Unassigning, or assigning someone else, needs the assign permission.
        access.require(Permission.INCIDENTS_ASSIGN, site_id)
    else:
        access.require(Permission.INCIDENTS_MANAGE, site_id)
    await check_assignee(session, access, body.assignee_id, site_id, Permission.INCIDENTS_ASSIGN)
    notes = await ops.assign(
        session, runtime.notifier, incident, body.assignee_id, actor, body.note
    )
    await session.commit()
    await runtime.notifier.deliver(notes)
    return await _detail(session, incident)


@router.post(
    "/{incident_id}/notes", response_model=IncidentDetail, status_code=status.HTTP_201_CREATED
)
async def add_incident_note(
    incident_id: uuid.UUID, body: NoteBody, session: SessionDep, actor: ActorDep, access: AccessDep
) -> IncidentDetail:
    incident = await _incident(session, access, incident_id, Permission.NOTES_ADD)
    if incident.status == IncidentStatus.CLOSED:
        raise HTTPException(status.HTTP_409_CONFLICT, "incident is closed")
    ops.event(session, incident, "note", actor, note=body.note)
    await session.commit()
    return await _detail(session, incident)


@router.post("/{incident_id}/alerts/{alert_id}", response_model=IncidentDetail)
async def link_incident_alert(
    incident_id: uuid.UUID,
    alert_id: uuid.UUID,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
) -> IncidentDetail:
    incident = await _incident(session, access, incident_id, Permission.INCIDENTS_MANAGE)
    if incident.status not in OPEN_INCIDENT_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, "incident is not open")
    alert, alert_site = await scoped_record(session, access, Alert, alert_id, "Alert")
    # Linking changes the alert too, so the caller needs the right on the alert's site.
    access.require(Permission.INCIDENTS_MANAGE, alert_site)
    access.require_writable(alert_site)
    if alert.incident_id == incident.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "alert is already linked to this incident")
    await ops.link_alert(session, incident, alert, actor)
    await session.commit()
    return await _detail(session, incident)
