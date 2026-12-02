"""Incident operations: every change writes a timeline event and an audit entry, and
notifies the people concerned. Callers commit, then deliver the returned notifications."""

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Asset
from app.models.operations import (
    SEVERITY_RANK,
    Alert,
    AlertSeverity,
    AlertStatus,
    Incident,
    IncidentEvent,
    IncidentStatus,
    Notification,
    User,
)
from app.operations.audit import audit
from app.operations.lifecycle import TransitionError, check_incident_transition, transition_label
from app.operations.notify import NotificationService


def _uid(user: User | None) -> uuid.UUID | None:
    return user.id if user is not None else None


async def active_user(session: AsyncSession, user_id: uuid.UUID | None, field: str) -> User | None:
    if user_id is None:
        return None
    user = await session.get(User, user_id)
    if user is None or not user.active:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"{field} is not an active user")
    return user


def event(
    session: AsyncSession,
    incident: Incident,
    kind: str,
    actor: User | None,
    *,
    at: datetime | None = None,
    note: str | None = None,
    from_status: str | None = None,
    to_status: str | None = None,
    **data: object,
) -> IncidentEvent:
    ev = IncidentEvent(
        id=uuid.uuid4(),
        incident_id=incident.id,
        at=at or datetime.now(UTC),
        kind=kind,
        actor_id=_uid(actor),
        from_status=from_status,
        to_status=to_status,
        note=note,
        data={k: str(v) if isinstance(v, uuid.UUID) else v for k, v in data.items()},
    )
    session.add(ev)
    return ev


async def link_alert(
    session: AsyncSession, incident: Incident, alert: Alert, actor: User | None
) -> None:
    if alert.asset_id != incident.asset_id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "alert belongs to a different machine"
        )
    if alert.incident_id is not None and alert.incident_id != incident.id:
        raise HTTPException(status.HTTP_409_CONFLICT, "alert is already linked to an incident")
    alert.incident_id = incident.id
    if SEVERITY_RANK[alert.severity] > SEVERITY_RANK[incident.severity]:
        incident.severity = alert.severity
    event(session, incident, "alert_linked", actor, note=alert.title, alert_id=alert.id)
    audit(
        session,
        action="incident.alert_linked",
        entity_type="incident",
        entity_id=incident.id,
        actor_id=_uid(actor),
        alert_id=alert.id,
    )


async def create_incident(
    session: AsyncSession,
    notifier: NotificationService,
    *,
    asset_id: uuid.UUID,
    title: str,
    description: str,
    severity: AlertSeverity | None,
    assignee_id: uuid.UUID | None,
    alerts: list[Alert],
    actor: User | None,
) -> tuple[Incident, list[Notification]]:
    asset = await session.get(Asset, asset_id)
    if asset is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "asset_id does not exist")
    assignee = await active_user(session, assignee_id, "assignee_id")
    if severity is None:
        severity = max(
            (a.severity for a in alerts),
            key=lambda s: SEVERITY_RANK[s],
            default=AlertSeverity.WARNING,
        )
    now = datetime.now(UTC)
    incident = Incident(
        id=uuid.uuid4(),
        asset_id=asset_id,
        title=title,
        description=description,
        severity=severity,
        status=IncidentStatus.OPEN,
        assignee_id=_uid(assignee),
        created_by_id=_uid(actor),
        opened_at=now,
    )
    session.add(incident)
    await session.flush()  # assigns the incident number
    event(session, incident, "created", actor, at=now, to_status=IncidentStatus.OPEN.value)
    audit(
        session,
        action="incident.created",
        entity_type="incident",
        entity_id=incident.id,
        actor_id=_uid(actor),
        machine=asset.tag,
        severity=severity,
        assignee_id=_uid(assignee),
    )
    for alert in alerts:
        await link_alert(session, incident, alert, actor)
    notes: list[Notification] = []
    label = f"INC-{incident.number} ({asset.tag})"
    if assignee is not None:
        event(session, incident, "assigned", actor, assignee=assignee.name)
        notes += notifier.notify(
            session,
            [assignee.id],
            kind="incident_assigned",
            severity=incident.severity,
            title=f"{label} assigned to you: {title}",
            link=f"/incidents/{incident.id}",
            entity_type="incident",
            entity_id=incident.id,
            exclude=_uid(actor),
        )
    if incident.severity in (AlertSeverity.CRITICAL, AlertSeverity.HIGH):
        notes += notifier.notify(
            session,
            await notifier.responders(session, incident.asset_id),
            kind="incident_opened",
            severity=incident.severity,
            title=f"{label} opened: {title}",
            link=f"/incidents/{incident.id}",
            entity_type="incident",
            entity_id=incident.id,
            exclude=_uid(actor),
        )
    return incident, notes


async def change_status(
    session: AsyncSession,
    notifier: NotificationService,
    incident: Incident,
    target: IncidentStatus,
    actor: User | None,
    *,
    note: str | None,
    root_cause: str | None,
    resolution: str | None,
) -> list[Notification]:
    try:
        check_incident_transition(
            incident.status, target, resolution=resolution or incident.resolution
        )
    except TransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    now = datetime.now(UTC)
    old = incident.status
    incident.status = target
    if target == IncidentStatus.ACKNOWLEDGED:
        incident.acknowledged_at = now
    elif target == IncidentStatus.INVESTIGATING:
        incident.investigating_at = incident.investigating_at or now
        incident.acknowledged_at = incident.acknowledged_at or now
        if old == IncidentStatus.RESOLVED:  # reopened
            incident.resolved_at = None
    elif target == IncidentStatus.RESOLVED:
        incident.resolved_at = now
        incident.acknowledged_at = incident.acknowledged_at or now
    elif target == IncidentStatus.CLOSED:
        incident.closed_at = now
    if root_cause is not None:
        incident.root_cause = root_cause
    if resolution is not None:
        incident.resolution = resolution
    event(
        session,
        incident,
        "reopened"
        if old == IncidentStatus.RESOLVED and target == IncidentStatus.INVESTIGATING
        else "status_changed",
        actor,
        at=now,
        note=note or (resolution if target == IncidentStatus.RESOLVED else None),
        from_status=old.value,
        to_status=target.value,
    )
    audit(
        session,
        action="incident.status_changed",
        entity_type="incident",
        entity_id=incident.id,
        actor_id=_uid(actor),
        status=(old, target),
        resolution=resolution,
    )
    if target in (IncidentStatus.RESOLVED, IncidentStatus.CLOSED):
        # Alerts linked to a resolved incident stay as they are: they resolve when their
        # condition clears. Acknowledge active ones so they stop asking for attention.
        linked = await session.scalars(
            select(Alert).where(
                Alert.incident_id == incident.id, Alert.status == AlertStatus.ACTIVE
            )
        )
        for alert in linked:
            alert.status = AlertStatus.ACKNOWLEDGED
            alert.acknowledged_at = now
            alert.acknowledged_by_id = _uid(actor)
    recipients = [incident.assignee_id, incident.created_by_id]
    return notifier.notify(
        session,
        recipients,
        kind="incident_status",
        severity=incident.severity,
        title=f"INC-{incident.number} {transition_label(old, target)}: {incident.title}",
        body=note or "",
        link=f"/incidents/{incident.id}",
        entity_type="incident",
        entity_id=incident.id,
        exclude=_uid(actor),
    )


async def assign(
    session: AsyncSession,
    notifier: NotificationService,
    incident: Incident,
    assignee_id: uuid.UUID | None,
    actor: User | None,
    note: str | None,
) -> list[Notification]:
    if incident.status == IncidentStatus.CLOSED:
        raise HTTPException(status.HTTP_409_CONFLICT, "incident is closed")
    assignee = await active_user(session, assignee_id, "assignee_id")
    if incident.assignee_id == assignee_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "incident already has this assignee")
    old = incident.assignee_id
    incident.assignee_id = assignee_id
    event(
        session,
        incident,
        "assigned" if assignee else "unassigned",
        actor,
        note=note,
        assignee=assignee.name if assignee else None,
    )
    audit(
        session,
        action="incident.assigned",
        entity_type="incident",
        entity_id=incident.id,
        actor_id=_uid(actor),
        assignee_id=(old, assignee_id),
    )
    if assignee is None:
        return []
    return notifier.notify(
        session,
        [assignee.id],
        kind="incident_assigned",
        severity=incident.severity,
        title=f"INC-{incident.number} assigned to you: {incident.title}",
        body=note or "",
        link=f"/incidents/{incident.id}",
        entity_type="incident",
        entity_id=incident.id,
        exclude=_uid(actor),
    )
