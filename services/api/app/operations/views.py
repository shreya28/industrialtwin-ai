"""ORM rows -> API schemas for milestone 7 (batch-loads machine tags and user refs)."""

import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Asset
from app.models.operations import (
    Alert,
    AlertStatus,
    Incident,
    IncidentEvent,
    User,
    WorkOrder,
    WorkOrderEvent,
    WorkOrderStatus,
)
from app.schemas.operations import (
    AlertRead,
    EventRead,
    IncidentRef,
    IncidentSummary,
    UserRef,
    WorkOrderSummary,
)

OPEN_WO = (WorkOrderStatus.PENDING, WorkOrderStatus.SCHEDULED, WorkOrderStatus.IN_PROGRESS)


def _secs(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round((end - start).total_seconds(), 1)


async def machines(
    session: AsyncSession, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str]]:
    wanted = set(ids)
    if not wanted:
        return {}
    rows = await session.execute(
        select(Asset.id, Asset.tag, Asset.name).where(Asset.id.in_(wanted))
    )
    return {aid: (tag, name) for aid, tag, name in rows}


async def users(session: AsyncSession, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, UserRef]:
    wanted = {i for i in ids if i is not None}
    if not wanted:
        return {}
    rows = await session.scalars(select(User).where(User.id.in_(wanted)))
    return {u.id: UserRef(id=u.id, name=u.name, role=u.role) for u in rows}


def source_link(alert: Alert) -> str | None:
    """Where the web app shows what raised the alert (sections of the machine page)."""
    section = {
        "anomaly": "anomalies",
        "prediction": "predictions",
        "machine_state": "operations",
    }.get(alert.source_type)
    return f"/machines/{alert.asset_id}#{section}" if section else None


async def alert_views(session: AsyncSession, alerts: Sequence[Alert]) -> list[AlertRead]:
    names = await machines(session, (a.asset_id for a in alerts))
    refs = await users(session, (a.acknowledged_by_id for a in alerts))
    incident_ids = {a.incident_id for a in alerts if a.incident_id is not None}
    incidents: dict[uuid.UUID, IncidentRef] = {}
    if incident_ids:
        for inc in await session.scalars(select(Incident).where(Incident.id.in_(incident_ids))):
            incidents[inc.id] = IncidentRef(id=inc.id, number=inc.number, status=inc.status)
    now = datetime.now(UTC)
    out: list[AlertRead] = []
    for a in alerts:
        tag, name = names.get(a.asset_id, ("?", "?"))
        end = a.resolved_at if a.status == AlertStatus.RESOLVED else now
        out.append(
            AlertRead(
                id=a.id,
                asset_id=a.asset_id,
                machine_tag=tag,
                machine_name=name,
                rule=a.rule,
                severity=a.severity,
                peak_severity=a.peak_severity,
                status=a.status,
                title=a.title,
                description=a.description,
                recommended_action=a.recommended_action,
                source_type=a.source_type,
                source_id=a.source_id,
                source_link=source_link(a),
                evidence=a.evidence or {},
                simulated=a.simulated,
                first_seen_at=a.first_seen_at,
                last_seen_at=a.last_seen_at,
                cleared_since=a.cleared_since,
                occurrences=a.occurrences,
                acknowledged_at=a.acknowledged_at,
                acknowledged_by=refs.get(a.acknowledged_by_id) if a.acknowledged_by_id else None,
                resolved_at=a.resolved_at,
                resolution=a.resolution,
                incident=incidents.get(a.incident_id) if a.incident_id else None,
                duration_s=_secs(a.first_seen_at, end) or 0.0,
            )
        )
    return out


async def incident_summaries(
    session: AsyncSession, incidents: Sequence[Incident]
) -> list[IncidentSummary]:
    names = await machines(session, (i.asset_id for i in incidents))
    refs = await users(session, (i.assignee_id for i in incidents))
    counts: dict[uuid.UUID, int] = {}
    if incidents:
        rows = await session.execute(
            select(Alert.incident_id, func.count())
            .where(Alert.incident_id.in_([i.id for i in incidents]))
            .group_by(Alert.incident_id)
        )
        counts = {iid: n for iid, n in rows if iid is not None}
    now = datetime.now(UTC)
    return [
        IncidentSummary(
            id=i.id,
            number=i.number,
            asset_id=i.asset_id,
            machine_tag=names.get(i.asset_id, ("?", "?"))[0],
            title=i.title,
            severity=i.severity,
            status=i.status,
            assignee=refs.get(i.assignee_id) if i.assignee_id else None,
            opened_at=i.opened_at,
            acknowledged_at=i.acknowledged_at,
            resolved_at=i.resolved_at,
            closed_at=i.closed_at,
            alert_count=counts.get(i.id, 0),
            time_to_acknowledge_s=_secs(i.opened_at, i.acknowledged_at),
            time_to_resolve_s=_secs(i.opened_at, i.resolved_at),
            open_duration_s=_secs(i.opened_at, i.resolved_at or now) or 0.0,
        )
        for i in incidents
    ]


async def work_order_summaries(
    session: AsyncSession, orders: Sequence[WorkOrder]
) -> list[WorkOrderSummary]:
    names = await machines(session, (w.asset_id for w in orders))
    refs = await users(session, (w.assignee_id for w in orders))
    now = datetime.now(UTC)
    return [
        WorkOrderSummary(
            id=w.id,
            number=w.number,
            asset_id=w.asset_id,
            machine_tag=names.get(w.asset_id, ("?", "?"))[0],
            title=w.title,
            priority=w.priority,
            status=w.status,
            source=w.source,
            assignee=refs.get(w.assignee_id) if w.assignee_id else None,
            due_at=w.due_at,
            scheduled_for=w.scheduled_for,
            completed_at=w.completed_at,
            created_at=w.created_at,
            overdue=w.status in OPEN_WO and w.due_at is not None and w.due_at < now,
        )
        for w in orders
    ]


async def event_views(
    session: AsyncSession, events: Sequence[IncidentEvent | WorkOrderEvent]
) -> list[EventRead]:
    refs = await users(session, (e.actor_id for e in events))
    return [
        EventRead(
            id=e.id,
            at=e.at,
            kind=e.kind,
            actor=refs.get(e.actor_id) if e.actor_id else None,
            from_status=e.from_status,
            to_status=e.to_status,
            note=e.note,
            data=e.data or {},
        )
        for e in events
    ]
