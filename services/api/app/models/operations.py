"""Milestone 7 storage: alerts, incidents, maintenance work orders, notifications, users
and the audit log (users became sign-in accounts in milestone 8).

History is preserved: machines with alerts, incidents or work orders cannot be deleted
(RESTRICT), users are deactivated rather than deleted, and status changes are recorded as
timeline events and audit entries instead of overwriting the past.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import Timestamps, UUIDPrimaryKey, str_enum


class UserRole(StrEnum):
    """Milestone 8 roles, from most to least privileged (see ``app.auth.permissions``)."""

    ORG_ADMIN = "org_admin"
    SITE_MANAGER = "site_manager"
    MAINTENANCE_ENGINEER = "maintenance_engineer"
    OPERATOR = "operator"
    VIEWER = "viewer"


class AlertSeverity(StrEnum):
    """Ordered from least to most severe."""

    INFO = "info"
    WARNING = "warning"
    HIGH = "high"
    CRITICAL = "critical"


SEVERITY_RANK: dict[AlertSeverity, int] = {s: i for i, s in enumerate(AlertSeverity)}


class AlertStatus(StrEnum):
    ACTIVE = "active"  # the condition is present
    ACKNOWLEDGED = "acknowledged"  # someone has seen it; still present
    RESOLVED = "resolved"  # the condition cleared (or it was resolved by hand)


class AlertRule(StrEnum):
    THRESHOLD = "threshold"  # sensor past a warning/alarm limit (machine state)
    OFFLINE = "offline"  # no telemetry
    FAILURE_RISK = "failure_risk"  # failure-risk model, sustained over two predictions
    HEALTH = "health"  # degradation / remaining useful life from the models
    ANOMALY = "anomaly"  # an open anomaly episode (milestone 5)


class IncidentStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"
    CLOSED = "closed"


class WorkOrderStatus(StrEnum):
    PENDING = "pending"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class WorkOrderPriority(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class User(UUIDPrimaryKey, Timestamps, Base):
    """A person in one organization: a sign-in account once they have set a password.

    Status: *invited* (no password yet), *active*, or *deactivated* (``active`` false).
    Users are deactivated, never deleted, so history that names them stays intact.
    """

    __tablename__ = "users"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    role: Mapped[UserRole] = mapped_column(str_enum(UserRole, "user_role"))
    active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def status(self) -> str:
        if not self.active:
            return "deactivated"
        return "active" if self.password_hash else "invited"


class Alert(UUIDPrimaryKey, Base):
    """One alert for one ongoing condition on one machine.

    ``(asset_id, rule, dedup_key)`` identifies the condition; a partial unique index allows
    only one unresolved alert per condition, so a condition that persists updates its alert
    instead of raising duplicates.
    """

    __tablename__ = "alerts"
    __table_args__ = (
        Index(
            "uq_alerts_open_condition",
            "asset_id",
            "rule",
            "dedup_key",
            unique=True,
            postgresql_where=text("status <> 'resolved'"),
        ),
        Index("ix_alerts_asset_id_first_seen_at", "asset_id", "first_seen_at"),
        Index("ix_alerts_status_severity", "status", "severity"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="RESTRICT"))
    rule: Mapped[AlertRule] = mapped_column(str_enum(AlertRule, "alert_rule"))
    dedup_key: Mapped[str] = mapped_column(String(120))
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity, "alert_severity"))
    peak_severity: Mapped[AlertSeverity] = mapped_column(
        str_enum(AlertSeverity, "alert_peak_severity")
    )
    status: Mapped[AlertStatus] = mapped_column(str_enum(AlertStatus, "alert_status"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    recommended_action: Mapped[str] = mapped_column(Text)
    # Where it came from: "machine_state", "prediction" or "anomaly" (+ the row's id).
    source_type: Mapped[str] = mapped_column(String(24))
    source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # True when the readings behind it came from the simulator (all of them, today).
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # When the condition was last observed absent; resolved after a hold period.
    cleared_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution: Mapped[str | None] = mapped_column(String(24))  # condition_cleared | manual
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("incidents.id", ondelete="SET NULL"), index=True
    )


class Incident(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "incidents"
    __table_args__ = (
        Index("ix_incidents_asset_id_opened_at", "asset_id", "opened_at"),
        Index("ix_incidents_status", "status"),
    )

    number: Mapped[int] = mapped_column(Integer, Identity(), unique=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[AlertSeverity] = mapped_column(str_enum(AlertSeverity, "incident_severity"))
    status: Mapped[IncidentStatus] = mapped_column(str_enum(IncidentStatus, "incident_status"))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT")
    )
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    investigating_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    root_cause: Mapped[str | None] = mapped_column(Text)
    resolution: Mapped[str | None] = mapped_column(Text)


class IncidentEvent(UUIDPrimaryKey, Base):
    """The incident timeline: creation, status changes, assignments, notes, linked alerts."""

    __tablename__ = "incident_events"
    __table_args__ = (Index("ix_incident_events_incident_id_at", "incident_id", "at"),)

    incident_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("incidents.id", ondelete="CASCADE")
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT")
    )
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str | None] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class WorkOrder(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "work_orders"
    __table_args__ = (
        Index("ix_work_orders_asset_id_created_at", "asset_id", "created_at"),
        Index("ix_work_orders_status_due_at", "status", "due_at"),
    )

    number: Mapped[int] = mapped_column(Integer, Identity(), unique=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="RESTRICT"))
    title: Mapped[str] = mapped_column(String(200))
    issue: Mapped[str] = mapped_column(Text)  # the detected issue
    recommended_action: Mapped[str] = mapped_column(Text)
    priority: Mapped[WorkOrderPriority] = mapped_column(
        str_enum(WorkOrderPriority, "work_order_priority")
    )
    status: Mapped[WorkOrderStatus] = mapped_column(str_enum(WorkOrderStatus, "work_order_status"))
    # "manual", "recommendation" (predictive models) or "incident".
    source: Mapped[str] = mapped_column(String(24))
    # Stable key of the recommendation it came from, to avoid recommending it again.
    recommendation_key: Mapped[str | None] = mapped_column(String(120))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT")
    )
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("incidents.id", ondelete="SET NULL"), index=True
    )
    alert_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("alerts.id", ondelete="SET NULL")
    )
    prediction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("machine_predictions.id", ondelete="SET NULL")
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completion_notes: Mapped[str | None] = mapped_column(Text)
    due_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkOrderEvent(UUIDPrimaryKey, Base):
    """Work order history: creation, status changes, assignment, scheduling, notes."""

    __tablename__ = "work_order_events"
    __table_args__ = (Index("ix_work_order_events_work_order_id_at", "work_order_id", "at"),)

    work_order_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("work_orders.id", ondelete="CASCADE")
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(24))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT")
    )
    from_status: Mapped[str | None] = mapped_column(String(24))
    to_status: Mapped[str | None] = mapped_column(String(24))
    note: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Notification(UUIDPrimaryKey, Base):
    """An in-app notification for one recipient."""

    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_recipient_id_created_at", "recipient_id", "created_at"),
        Index(
            "ix_notifications_unread",
            "recipient_id",
            postgresql_where=text("read_at IS NULL"),
        ),
    )

    recipient_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(32))  # critical_alert | incident_* | maintenance_*
    severity: Mapped[AlertSeverity] = mapped_column(
        str_enum(AlertSeverity, "notification_severity")
    )
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str | None] = mapped_column(String(200))  # web route
    entity_type: Mapped[str | None] = mapped_column(String(24))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(UUIDPrimaryKey, Base):
    """Append-only record of important changes.

    A database trigger rejects UPDATE and DELETE (migration 0008), and another fills
    ``site_id`` and ``organization_id`` from the entity when the writer did not.
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_entity", "entity_type", "entity_id", "at"),
        Index("ix_audit_log_at", "at"),
        Index("ix_audit_log_organization_id_at", "organization_id", "at"),
        Index("ix_audit_log_site_id_at", "site_id", "at"),
    )

    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # NULL = the system (alert engine, scheduler) or an unauthenticated attempt.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(48))
    entity_type: Mapped[str] = mapped_column(String(24))
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    changes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # No foreign keys: audit rows must outlive (and never block) changes to what they name.
    organization_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
