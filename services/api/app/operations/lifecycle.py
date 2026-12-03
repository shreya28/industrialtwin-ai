"""Allowed status transitions for incidents and work orders (pure, unit-tested)."""

from app.models.operations import IncidentStatus, WorkOrderStatus

INCIDENT_TRANSITIONS: dict[IncidentStatus, frozenset[IncidentStatus]] = {
    IncidentStatus.OPEN: frozenset(
        {IncidentStatus.ACKNOWLEDGED, IncidentStatus.INVESTIGATING, IncidentStatus.RESOLVED}
    ),
    IncidentStatus.ACKNOWLEDGED: frozenset({IncidentStatus.INVESTIGATING, IncidentStatus.RESOLVED}),
    IncidentStatus.INVESTIGATING: frozenset({IncidentStatus.RESOLVED}),
    # Reopening a resolved incident sends it back to investigation.
    IncidentStatus.RESOLVED: frozenset({IncidentStatus.CLOSED, IncidentStatus.INVESTIGATING}),
    IncidentStatus.CLOSED: frozenset(),
}

WORK_ORDER_TRANSITIONS: dict[WorkOrderStatus, frozenset[WorkOrderStatus]] = {
    WorkOrderStatus.PENDING: frozenset(
        {WorkOrderStatus.SCHEDULED, WorkOrderStatus.IN_PROGRESS, WorkOrderStatus.CANCELLED}
    ),
    WorkOrderStatus.SCHEDULED: frozenset(
        {WorkOrderStatus.PENDING, WorkOrderStatus.IN_PROGRESS, WorkOrderStatus.CANCELLED}
    ),
    WorkOrderStatus.IN_PROGRESS: frozenset({WorkOrderStatus.COMPLETED, WorkOrderStatus.CANCELLED}),
    WorkOrderStatus.COMPLETED: frozenset(),
    WorkOrderStatus.CANCELLED: frozenset(),
}

OPEN_INCIDENT_STATUSES = (
    IncidentStatus.OPEN,
    IncidentStatus.ACKNOWLEDGED,
    IncidentStatus.INVESTIGATING,
)
OPEN_WORK_ORDER_STATUSES = (
    WorkOrderStatus.PENDING,
    WorkOrderStatus.SCHEDULED,
    WorkOrderStatus.IN_PROGRESS,
)


class TransitionError(ValueError):
    """A status change the lifecycle does not allow, or one missing required details."""


def check_incident_transition(
    current: IncidentStatus, target: IncidentStatus, *, resolution: str | None
) -> None:
    if target == current:
        raise TransitionError(f"incident is already {current.value}")
    if target not in INCIDENT_TRANSITIONS[current]:
        allowed = ", ".join(sorted(s.value for s in INCIDENT_TRANSITIONS[current])) or "none"
        raise TransitionError(
            f"cannot move an incident from {current.value} to {target.value} (allowed: {allowed})"
        )
    if target == IncidentStatus.RESOLVED and not (resolution and resolution.strip()):
        raise TransitionError("resolving an incident requires resolution details")


def check_work_order_transition(
    current: WorkOrderStatus,
    target: WorkOrderStatus,
    *,
    scheduled: bool,
    completion_notes: str | None,
) -> None:
    if target == current:
        raise TransitionError(f"work order is already {current.value}")
    if target not in WORK_ORDER_TRANSITIONS[current]:
        allowed = ", ".join(sorted(s.value for s in WORK_ORDER_TRANSITIONS[current])) or "none"
        raise TransitionError(
            f"cannot move a work order from {current.value} to {target.value} (allowed: {allowed})"
        )
    if target == WorkOrderStatus.SCHEDULED and not scheduled:
        raise TransitionError("scheduling a work order requires scheduled_for")
    if target == WorkOrderStatus.COMPLETED and not (completion_notes and completion_notes.strip()):
        raise TransitionError("completing a work order requires completion_notes")


def status_label(status: object) -> str:
    """Human label for a lifecycle status ("in_progress" → "In progress")."""
    value = getattr(status, "value", status)
    return str(value or "—").replace("_", " ").capitalize()


def transition_label(old: object, new: object) -> str:
    return f"{status_label(old)} → {status_label(new)}"
