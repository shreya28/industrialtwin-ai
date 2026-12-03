"""Predictive maintenance work orders (milestone 7): pending -> scheduled -> in progress ->
completed (or cancelled), with assignment, notes and history; plus recommendations from
the predictive models."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import ColumnElement, case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import Access, AccessDep, check_assignee, scoped_record
from app.api.actor import ActorDep, actor_id
from app.api.deps import PaginationDep, SessionDep, paginate
from app.auth.permissions import Permission
from app.models import Asset, MachinePrediction, Site
from app.models.operations import (
    Alert,
    AlertSeverity,
    Incident,
    Notification,
    User,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderPriority,
    WorkOrderStatus,
)
from app.operations.audit import audit
from app.operations.engine import load_facts
from app.operations.incidents import active_user
from app.operations.incidents import event as incident_event
from app.operations.lifecycle import (
    OPEN_WORK_ORDER_STATUSES,
    TransitionError,
    check_work_order_transition,
    transition_label,
)
from app.operations.notify import NotificationService
from app.operations.recommend import PRIORITY_ORDER, recommendations_for
from app.operations.views import event_views, machines, users, work_order_summaries
from app.schemas.common import Page
from app.schemas.operations import (
    AssignBody,
    IncidentRef,
    MaintenanceRecommendation,
    NoteBody,
    WorkOrderCreate,
    WorkOrderDetail,
    WorkOrderStatusChange,
    WorkOrderSummary,
    WorkOrderUpdate,
)
from app.telemetry.runtime import RuntimeDep

router = APIRouter(tags=["maintenance"])

PRIORITY_RANK = case(
    {p.value: i for i, p in enumerate(WorkOrderPriority)}, value=WorkOrder.priority, else_=-1
)
SORTS = {
    "created_at": WorkOrder.created_at,
    "due_at": WorkOrder.due_at,
    "priority": PRIORITY_RANK,
    "number": WorkOrder.number,
}


def _uid(user: User | None) -> uuid.UUID | None:
    return user.id if user is not None else None


def _event(
    session: AsyncSession,
    wo: WorkOrder,
    kind: str,
    actor: User | None,
    *,
    note: str | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    **data: object,
) -> None:
    session.add(
        WorkOrderEvent(
            id=uuid.uuid4(),
            work_order_id=wo.id,
            at=datetime.now(UTC),
            kind=kind,
            actor_id=_uid(actor),
            note=note,
            from_status=from_status,
            to_status=to_status,
            data={k: str(v) if isinstance(v, uuid.UUID | datetime) else v for k, v in data.items()},
        )
    )


def _notify_assignee(
    session: AsyncSession,
    notifier: NotificationService,
    wo: WorkOrder,
    tag: str,
    actor: User | None,
) -> list[Notification]:
    return notifier.notify(
        session,
        [wo.assignee_id],
        kind="work_order_assigned",
        severity=_severity(wo.priority),
        title=f"WO-{wo.number} assigned to you: {wo.title} ({tag})",
        body=wo.recommended_action,
        link=f"/maintenance/{wo.id}",
        entity_type="work_order",
        entity_id=wo.id,
        exclude=_uid(actor),
    )


def _severity(priority: WorkOrderPriority) -> AlertSeverity:
    return {
        WorkOrderPriority.LOW: AlertSeverity.INFO,
        WorkOrderPriority.MEDIUM: AlertSeverity.WARNING,
        WorkOrderPriority.HIGH: AlertSeverity.HIGH,
        WorkOrderPriority.URGENT: AlertSeverity.CRITICAL,
    }[priority]


@router.get("/maintenance/recommendations", response_model=list[MaintenanceRecommendation])
async def maintenance_recommendations(
    session: SessionDep,
    runtime: RuntimeDep,
    access: AccessDep,
    machine_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
) -> list[MaintenanceRecommendation]:
    """Maintenance the predictive models suggest now, minus anything that already has an
    open work order. Simulated machines' recommendations are marked ``simulated``."""
    now = datetime.now(UTC)
    visible = set(
        await session.scalars(select(Asset.id).where(Asset.site_id.in_(access.site_scope(site_id))))
    )
    facts, predictions, anomalies = await load_facts(
        session, now, runtime.alerts.prediction_max_age
    )
    open_keys = set(
        await session.scalars(
            select(WorkOrder.recommendation_key).where(
                WorkOrder.recommendation_key.is_not(None),
                WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES),
            )
        )
    )
    out = []
    for m in facts:
        if m.asset_id not in visible or (machine_id and m.asset_id != machine_id):
            continue
        for r in recommendations_for(
            m, predictions.get(m.asset_id, []), anomalies.get(m.asset_id, []), now
        ):
            if r.key not in open_keys:
                out.append(MaintenanceRecommendation(**r.__dict__))
    out.sort(key=lambda r: (PRIORITY_ORDER[r.priority], r.due_at))
    return out


@router.get("/work-orders", response_model=Page[WorkOrderSummary])
async def list_work_orders(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    site_id: uuid.UUID | None = None,
    status_: Annotated[list[WorkOrderStatus] | None, Query(alias="status")] = None,
    priority: Annotated[list[WorkOrderPriority] | None, Query()] = None,
    open_: Annotated[
        bool | None, Query(alias="open", description="Only open (true) or done")
    ] = None,
    overdue: bool = False,
    machine_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Search title or machine")] = None,
    sort: Literal["created_at", "due_at", "priority", "number"] = "created_at",
    order: Literal["asc", "desc"] = "desc",
) -> Page[WorkOrderSummary]:
    col = SORTS[sort]
    stmt = (
        select(WorkOrder)
        .join(Asset, Asset.id == WorkOrder.asset_id)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
    )
    if status_:
        stmt = stmt.where(WorkOrder.status.in_(status_))
    if priority:
        stmt = stmt.where(WorkOrder.priority.in_(priority))
    if open_ is not None:
        cond = WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES)
        stmt = stmt.where(cond if open_ else ~cond)
    if overdue:
        stmt = stmt.where(
            WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES), WorkOrder.due_at < datetime.now(UTC)
        )
    if machine_id:
        stmt = stmt.where(WorkOrder.asset_id == machine_id)
    if assignee_id:
        stmt = stmt.where(WorkOrder.assignee_id == assignee_id)
    if q:
        pattern = f"%{q}%"
        conds: list[ColumnElement[bool]] = [
            WorkOrder.title.ilike(pattern),
            Asset.tag.ilike(pattern),
        ]
        digits = q.upper().removeprefix("WO-")
        if digits.isdigit():
            conds.append(WorkOrder.number == int(digits))
        stmt = stmt.where(or_(*conds))
    ordered = col.desc() if order == "desc" else col.asc()
    stmt = stmt.order_by(ordered.nulls_last(), WorkOrder.id)
    items, total = await paginate(session, stmt, page)
    return Page(
        items=await work_order_summaries(session, items),
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


async def _detail(session: AsyncSession, wo: WorkOrder) -> WorkOrderDetail:
    await session.refresh(wo)  # server-side updated_at after a commit
    summary = (await work_order_summaries(session, [wo]))[0]
    events = list(
        await session.scalars(
            select(WorkOrderEvent)
            .where(WorkOrderEvent.work_order_id == wo.id)
            .order_by(WorkOrderEvent.at, WorkOrderEvent.id)
        )
    )
    refs = await users(session, [wo.created_by_id])
    names = await machines(session, [wo.asset_id])
    incident = await session.get(Incident, wo.incident_id) if wo.incident_id else None
    return WorkOrderDetail(
        **summary.model_dump(),
        machine_name=names.get(wo.asset_id, ("?", "?"))[1],
        issue=wo.issue,
        recommended_action=wo.recommended_action,
        recommendation_key=wo.recommendation_key,
        created_by=refs.get(wo.created_by_id) if wo.created_by_id else None,
        incident=IncidentRef(id=incident.id, number=incident.number, status=incident.status)
        if incident
        else None,
        alert_id=wo.alert_id,
        prediction_id=wo.prediction_id,
        evidence=wo.evidence or {},
        started_at=wo.started_at,
        completion_notes=wo.completion_notes,
        updated_at=wo.updated_at,
        events=await event_views(session, events),
    )


@router.post("/work-orders", response_model=WorkOrderDetail, status_code=status.HTTP_201_CREATED)
async def create_work_order(
    body: WorkOrderCreate,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
    runtime: RuntimeDep,
) -> WorkOrderDetail:
    asset = await session.get(Asset, body.asset_id)
    if asset is None or asset.site_id not in access.sites:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "asset_id does not exist")
    access.require(Permission.WORK_ORDERS_MANAGE, asset.site_id)
    access.require_writable(asset.site_id)
    await check_assignee(
        session, access, body.assignee_id, asset.site_id, Permission.WORK_ORDERS_ASSIGN
    )
    assignee = await active_user(session, body.assignee_id, "assignee_id")
    incident = None
    if body.incident_id is not None:
        incident = await session.get(Incident, body.incident_id)
        if incident is None or incident.asset_id != asset.id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "incident_id is not an incident on this machine",
            )
    if body.alert_id is not None:
        alert = await session.get(Alert, body.alert_id)
        if alert is None or alert.asset_id != asset.id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "alert_id is not an alert on this machine"
            )
    if body.prediction_id is not None:
        pred = await session.get(MachinePrediction, body.prediction_id)
        if pred is None or pred.asset_id != asset.id:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "prediction_id is not a prediction for this machine",
            )
    if body.recommendation_key is not None:
        duplicate = await session.scalar(
            # Only this organization's work orders: keys are guessable, so a global check
            # would let one tenant block (and learn about) another's recommendations.
            select(WorkOrder.number)
            .join(Asset, Asset.id == WorkOrder.asset_id)
            .join(Site, Site.id == Asset.site_id)
            .where(
                WorkOrder.recommendation_key == body.recommendation_key,
                WorkOrder.status.in_(OPEN_WORK_ORDER_STATUSES),
                Site.organization_id == access.organization.id,
            )
        )
        if duplicate is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"WO-{duplicate} is already open for this recommendation",
            )
    source = "recommendation" if body.recommendation_key else "incident" if incident else "manual"
    wo = WorkOrder(
        id=uuid.uuid4(),
        **body.model_dump(exclude={"assignee_id"}),
        assignee_id=_uid(assignee),
        status=WorkOrderStatus.PENDING,
        source=source,
        created_by_id=_uid(actor),
    )
    session.add(wo)
    await session.flush()
    _event(session, wo, "created", actor, to_status=WorkOrderStatus.PENDING.value, source=source)
    audit(
        session,
        action="work_order.created",
        entity_type="work_order",
        entity_id=wo.id,
        actor_id=_uid(actor),
        machine=asset.tag,
        priority=wo.priority,
        source=source,
        assignee_id=_uid(assignee),
    )
    if incident is not None:
        incident_event(
            session,
            incident,
            "work_order",
            actor,
            note=f"WO-{wo.number}: {wo.title}",
            work_order_id=wo.id,
        )
    notes: list[Notification] = []
    if assignee is not None:
        _event(session, wo, "assigned", actor, assignee=assignee.name)
        notes = _notify_assignee(session, runtime.notifier, wo, asset.tag, actor)
    await session.commit()
    await runtime.notifier.deliver(notes)
    return await _detail(session, wo)


async def _work_order(
    session: SessionDep, access: Access, work_order_id: uuid.UUID, permission: Permission | None
) -> WorkOrder:
    """A work order on one of the caller's sites (404 otherwise); with a permission, also
    checks the caller may change it and that the site is not archived."""
    wo, site_id = await scoped_record(session, access, WorkOrder, work_order_id, "Work order")
    if permission is not None:
        access.require(permission, site_id)
        access.require_writable(site_id)
    return wo


@router.get("/work-orders/{work_order_id}", response_model=WorkOrderDetail)
async def get_work_order(
    work_order_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> WorkOrderDetail:
    return await _detail(session, await _work_order(session, access, work_order_id, None))


@router.patch("/work-orders/{work_order_id}", response_model=WorkOrderDetail)
async def update_work_order(
    work_order_id: uuid.UUID,
    body: WorkOrderUpdate,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
) -> WorkOrderDetail:
    wo = await _work_order(session, access, work_order_id, Permission.WORK_ORDERS_MANAGE)
    if wo.status not in OPEN_WORK_ORDER_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"work order is {wo.status.value}")
    changed: dict[str, Any] = {}
    for field, value in body.changes().items():
        old = getattr(wo, field)
        if old != value:
            changed[field] = (old, value)
            setattr(wo, field, value)
    if "due_at" in changed:
        wo.due_notified_at = None  # remind again for the new due date
    if changed:
        _event(session, wo, "updated", actor, fields=sorted(changed))
        audit(
            session,
            action="work_order.updated",
            entity_type="work_order",
            entity_id=wo.id,
            actor_id=actor_id(actor),
            **changed,
        )
        await session.commit()
    return await _detail(session, wo)


@router.post("/work-orders/{work_order_id}/status", response_model=WorkOrderDetail)
async def change_work_order_status(
    work_order_id: uuid.UUID,
    body: WorkOrderStatusChange,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
    runtime: RuntimeDep,
) -> WorkOrderDetail:
    wo = await _work_order(session, access, work_order_id, Permission.WORK_ORDERS_MANAGE)
    try:
        check_work_order_transition(
            wo.status,
            body.status,
            scheduled=body.scheduled_for is not None,
            completion_notes=body.completion_notes,
        )
    except TransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    now = datetime.now(UTC)
    old = wo.status
    wo.status = body.status
    if body.status == WorkOrderStatus.SCHEDULED:
        wo.scheduled_for = body.scheduled_for
    elif body.status == WorkOrderStatus.PENDING:
        wo.scheduled_for = None
    elif body.status == WorkOrderStatus.IN_PROGRESS:
        wo.started_at = wo.started_at or now
    elif body.status == WorkOrderStatus.COMPLETED:
        wo.completed_at = now
        wo.completion_notes = body.completion_notes
    _event(
        session,
        wo,
        "status_changed",
        actor,
        note=body.note or body.completion_notes,
        from_status=old.value,
        to_status=body.status.value,
        scheduled_for=body.scheduled_for,
    )
    audit(
        session,
        action="work_order.status_changed",
        entity_type="work_order",
        entity_id=wo.id,
        actor_id=_uid(actor),
        status=(old, body.status),
        scheduled_for=body.scheduled_for,
    )
    tag = (await machines(session, [wo.asset_id])).get(wo.asset_id, ("?", "?"))[0]
    if wo.incident_id is not None and body.status == WorkOrderStatus.COMPLETED:
        incident = await session.get(Incident, wo.incident_id)
        if incident is not None:
            incident_event(
                session,
                incident,
                "work_order",
                actor,
                note=f"WO-{wo.number} completed: {body.completion_notes}",
                work_order_id=wo.id,
            )
    notes = runtime.notifier.notify(
        session,
        [wo.assignee_id, wo.created_by_id],
        kind="work_order_status",
        severity=_severity(wo.priority),
        title=f"WO-{wo.number} {transition_label(old, body.status)}: {wo.title} ({tag})",
        body=body.note or "",
        link=f"/maintenance/{wo.id}",
        entity_type="work_order",
        entity_id=wo.id,
        exclude=_uid(actor),
    )
    await session.commit()
    await runtime.notifier.deliver(notes)
    return await _detail(session, wo)


@router.post("/work-orders/{work_order_id}/assign", response_model=WorkOrderDetail)
async def assign_work_order(
    work_order_id: uuid.UUID,
    body: AssignBody,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
    runtime: RuntimeDep,
) -> WorkOrderDetail:
    wo, site_id = await scoped_record(session, access, WorkOrder, work_order_id, "Work order")
    access.require_writable(site_id)
    if body.assignee_id is None or body.assignee_id != access.user.id:
        access.require(Permission.WORK_ORDERS_ASSIGN, site_id)
    else:
        access.require(Permission.WORK_ORDERS_MANAGE, site_id)
    await check_assignee(session, access, body.assignee_id, site_id, Permission.WORK_ORDERS_ASSIGN)
    if wo.status not in OPEN_WORK_ORDER_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"work order is {wo.status.value}")
    assignee = await active_user(session, body.assignee_id, "assignee_id")
    if wo.assignee_id == body.assignee_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "work order already has this assignee")
    old = wo.assignee_id
    wo.assignee_id = body.assignee_id
    wo.due_notified_at = None  # the new assignee gets the due-date reminder
    _event(
        session,
        wo,
        "assigned" if assignee else "unassigned",
        actor,
        note=body.note,
        assignee=assignee.name if assignee else None,
    )
    audit(
        session,
        action="work_order.assigned",
        entity_type="work_order",
        entity_id=wo.id,
        actor_id=_uid(actor),
        assignee_id=(old, body.assignee_id),
    )
    notes: list[Notification] = []
    if assignee is not None:
        tag = (await machines(session, [wo.asset_id])).get(wo.asset_id, ("?", "?"))[0]
        notes = _notify_assignee(session, runtime.notifier, wo, tag, actor)
    await session.commit()
    await runtime.notifier.deliver(notes)
    return await _detail(session, wo)


@router.post(
    "/work-orders/{work_order_id}/notes",
    response_model=WorkOrderDetail,
    status_code=status.HTTP_201_CREATED,
)
async def add_work_order_note(
    work_order_id: uuid.UUID,
    body: NoteBody,
    session: SessionDep,
    actor: ActorDep,
    access: AccessDep,
) -> WorkOrderDetail:
    wo = await _work_order(session, access, work_order_id, Permission.NOTES_ADD)
    _event(session, wo, "note", actor, note=body.note)
    await session.commit()
    return await _detail(session, wo)
