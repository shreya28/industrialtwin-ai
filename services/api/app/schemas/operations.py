"""Milestone 7 API schemas: users, alerts, incidents, work orders, notifications, audit."""

import uuid
from datetime import datetime
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.models.operations import (
    AlertRule,
    AlertSeverity,
    AlertStatus,
    IncidentStatus,
    UserRole,
    WorkOrderPriority,
    WorkOrderStatus,
)
from app.schemas.common import Name, PatchModel


def _strip(value: object) -> object:
    return value.strip() if isinstance(value, str) else value


def _strip_lower(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


def _strip_to_none(value: object) -> object:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


Email = Annotated[
    str,
    BeforeValidator(_strip_lower),
    Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
]
Title = Annotated[str, BeforeValidator(_strip), Field(min_length=3, max_length=200)]
LongText = Annotated[str, BeforeValidator(_strip), Field(max_length=4000)]
RequiredText = Annotated[str, BeforeValidator(_strip), Field(min_length=1, max_length=4000)]
OptionalLongText = Annotated[
    Annotated[str, Field(max_length=4000)] | None, BeforeValidator(_strip_to_none)
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- users -------------------------------------------------------------------------------


class UserRef(BaseModel):
    id: uuid.UUID
    name: str
    role: UserRole


class UserCreate(Strict):
    name: Name
    email: Email
    role: UserRole


class UserUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"name", "email", "role", "active"})
    name: Name | None = None
    email: Email | None = None
    role: UserRole | None = None
    active: bool | None = None


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    email: str
    role: UserRole
    active: bool
    created_at: datetime


# --- alerts ------------------------------------------------------------------------------


class IncidentRef(BaseModel):
    id: uuid.UUID
    number: int
    status: IncidentStatus


class AlertRead(BaseModel):
    id: uuid.UUID
    asset_id: uuid.UUID
    machine_tag: str
    machine_name: str
    rule: AlertRule
    severity: AlertSeverity
    peak_severity: AlertSeverity
    status: AlertStatus
    title: str
    description: str
    recommended_action: str
    source_type: str
    source_id: uuid.UUID | None
    source_link: str | None = Field(description="Web route of the originating record")
    evidence: dict[str, Any]
    simulated: bool
    first_seen_at: datetime
    last_seen_at: datetime
    cleared_since: datetime | None
    occurrences: int
    acknowledged_at: datetime | None
    acknowledged_by: UserRef | None
    resolved_at: datetime | None
    resolution: str | None
    incident: IncidentRef | None
    duration_s: float


class AlertAction(Strict):
    note: OptionalLongText = None


class AlertToIncident(Strict):
    """Open a new incident from the alert, or link it to an existing open incident."""

    incident_id: uuid.UUID | None = None
    title: Title | None = None
    assignee_id: uuid.UUID | None = None


# --- incidents ---------------------------------------------------------------------------


class EventRead(BaseModel):
    id: uuid.UUID
    at: datetime
    kind: str
    actor: UserRef | None
    from_status: str | None
    to_status: str | None
    note: str | None
    data: dict[str, Any]


class WorkOrderRef(BaseModel):
    id: uuid.UUID
    number: int
    title: str
    status: WorkOrderStatus
    priority: WorkOrderPriority


class IncidentSummary(BaseModel):
    id: uuid.UUID
    number: int
    asset_id: uuid.UUID
    machine_tag: str
    title: str
    severity: AlertSeverity
    status: IncidentStatus
    assignee: UserRef | None
    opened_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    alert_count: int
    time_to_acknowledge_s: float | None
    time_to_resolve_s: float | None
    open_duration_s: float = Field(description="Opened until resolved (or until now)")


class IncidentDetail(IncidentSummary):
    description: str
    root_cause: str | None
    resolution: str | None
    investigating_at: datetime | None
    created_by: UserRef | None
    machine_name: str
    alerts: list[AlertRead]
    events: list[EventRead]
    work_orders: list[WorkOrderRef]


class IncidentCreate(Strict):
    asset_id: uuid.UUID | None = Field(
        default=None, description="Required unless alert_ids are given"
    )
    title: Title
    description: LongText = ""
    severity: AlertSeverity | None = Field(
        default=None, description="Default: the most severe linked alert, else warning"
    )
    assignee_id: uuid.UUID | None = None
    alert_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)


class IncidentUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"title", "severity", "description"})
    title: Title | None = None
    description: LongText | None = None
    severity: AlertSeverity | None = None
    root_cause: OptionalLongText = None


class IncidentStatusChange(Strict):
    status: IncidentStatus
    note: OptionalLongText = None
    root_cause: OptionalLongText = None
    resolution: OptionalLongText = Field(default=None, description="Required to resolve")


class AssignBody(Strict):
    assignee_id: uuid.UUID | None
    note: OptionalLongText = None


class NoteBody(Strict):
    note: RequiredText


# --- work orders -------------------------------------------------------------------------


class WorkOrderSummary(BaseModel):
    id: uuid.UUID
    number: int
    asset_id: uuid.UUID
    machine_tag: str
    title: str
    priority: WorkOrderPriority
    status: WorkOrderStatus
    source: str
    assignee: UserRef | None
    due_at: datetime | None
    scheduled_for: datetime | None
    completed_at: datetime | None
    created_at: datetime
    overdue: bool


class WorkOrderDetail(WorkOrderSummary):
    machine_name: str
    issue: str
    recommended_action: str
    recommendation_key: str | None
    created_by: UserRef | None
    incident: IncidentRef | None
    alert_id: uuid.UUID | None
    prediction_id: uuid.UUID | None
    evidence: dict[str, Any]
    started_at: datetime | None
    completion_notes: str | None
    updated_at: datetime
    events: list[EventRead]


class WorkOrderCreate(Strict):
    asset_id: uuid.UUID
    title: Title
    issue: RequiredText
    recommended_action: RequiredText
    priority: WorkOrderPriority = WorkOrderPriority.MEDIUM
    due_at: datetime | None = None
    assignee_id: uuid.UUID | None = None
    incident_id: uuid.UUID | None = None
    alert_id: uuid.UUID | None = None
    prediction_id: uuid.UUID | None = None
    recommendation_key: Annotated[str, Field(max_length=120)] | None = Field(
        default=None, description="Set when created from a maintenance recommendation"
    )
    evidence: dict[str, Any] = Field(default_factory=dict)


class WorkOrderUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset(
        {"title", "issue", "recommended_action", "priority"}
    )
    title: Title | None = None
    issue: RequiredText | None = None
    recommended_action: RequiredText | None = None
    priority: WorkOrderPriority | None = None
    due_at: datetime | None = None


class WorkOrderStatusChange(Strict):
    status: WorkOrderStatus
    note: OptionalLongText = None
    scheduled_for: datetime | None = Field(default=None, description="Required to schedule")
    completion_notes: OptionalLongText = Field(default=None, description="Required to complete")


class MaintenanceRecommendation(BaseModel):
    key: str
    asset_id: uuid.UUID
    machine_tag: str
    kind: str
    title: str
    issue: str
    recommended_action: str
    priority: WorkOrderPriority
    due_at: datetime
    prediction_id: uuid.UUID | None
    evidence: dict[str, Any]
    simulated: bool


# --- notifications and audit -------------------------------------------------------------


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    created_at: datetime
    kind: str
    severity: AlertSeverity
    title: str
    body: str
    link: str | None
    entity_type: str | None
    entity_id: uuid.UUID | None
    read_at: datetime | None


class UnreadCount(BaseModel):
    unread: int
    channels: list[str] = Field(description="Delivery channels in use (in_app only today)")


class AuditRead(BaseModel):
    id: uuid.UUID
    at: datetime
    actor: UserRef | None
    action: str
    entity_type: str
    entity_id: uuid.UUID
    changes: dict[str, Any]


# --- operations overview -----------------------------------------------------------------


class OperationsSummary(BaseModel):
    active_alerts: dict[str, int] = Field(description="Unresolved alerts by severity")
    active_alerts_total: int
    unacknowledged_alerts: int
    open_incidents: dict[str, int] = Field(description="Open incidents by status")
    open_incidents_total: int
    unresolved_critical: int = Field(
        description="Unresolved critical alerts plus open critical incidents"
    )
    work_orders: dict[str, int] = Field(description="Open work orders by status")
    overdue_work_orders: int
    engine_last_run_at: datetime | None
    simulated: bool = Field(description="True while every monitored machine is simulated")


class MachineOperations(BaseModel):
    asset_id: uuid.UUID
    machine_tag: str
    machine_name: str
    active_alerts: int
    worst_active_severity: AlertSeverity | None
    incidents_total: int
    incidents_open: int
    last_incident_at: datetime | None
    work_orders_open: int
    maintenance_completed: int
    last_maintenance_at: datetime | None


class TimelineItem(BaseModel):
    at: datetime
    kind: Literal[
        "alert_raised",
        "alert_resolved",
        "incident_opened",
        "incident_status",
        "work_order_created",
        "work_order_status",
    ]
    title: str
    detail: str | None
    severity: AlertSeverity | None
    status: str | None
    entity_type: str
    entity_id: uuid.UUID
    link: str
