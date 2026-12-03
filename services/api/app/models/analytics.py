"""Milestone 9 storage: telemetry rollups and operational recommendations.

``machine_rollups`` holds one row per machine and 15-minute bucket, derived from
``machine_readings`` (which stay untouched). Readings are first averaged per minute, so
duplicates and different sampling rates weigh each minute once; the bucket then keeps sums
and counts of those minute averages, so any longer period (hour, day, week, month) can be
aggregated exactly. 15 minutes divides every real UTC offset, so local days and hours are
exact in every site timezone.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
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

ROLLUP_MINUTES = 15


class MachineRollup(Base):
    __tablename__ = "machine_rollups"
    __table_args__ = (Index("ix_machine_rollups_bucket", "bucket"),)

    asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True
    )
    bucket: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    samples: Mapped[int] = mapped_column(Integer)  # raw readings
    minutes_reporting: Mapped[int] = mapped_column(Integer)  # minutes with >= 1 reading
    minutes_running: Mapped[int] = mapped_column(Integer)  # rotating / drawing power
    # Per-minute averages: sum and number of minutes with data, per metric.
    power_sum_kw: Mapped[float] = mapped_column(Float)  # energy kWh = power_sum_kw / 60
    power_minutes: Mapped[int] = mapped_column(Integer)
    power_peak_kw: Mapped[float | None] = mapped_column(Float)  # highest 1-minute average
    utilization_sum: Mapped[float] = mapped_column(Float)
    utilization_minutes: Mapped[int] = mapped_column(Integer)
    temperature_sum: Mapped[float] = mapped_column(Float)
    temperature_minutes: Mapped[int] = mapped_column(Integer)
    vibration_sum: Mapped[float] = mapped_column(Float)
    vibration_minutes: Mapped[int] = mapped_column(Integer)
    # Minutes by the most severe state reported in the minute.
    minutes_normal: Mapped[int] = mapped_column(Integer)
    minutes_degraded: Mapped[int] = mapped_column(Integer)
    minutes_warning: Mapped[int] = mapped_column(Integer)
    minutes_critical: Mapped[int] = mapped_column(Integer)
    # Simulator ground truth (absent for real hardware).
    health_sum: Mapped[float] = mapped_column(Float)
    health_minutes: Mapped[int] = mapped_column(Integer)
    simulated_minutes: Mapped[int] = mapped_column(Integer)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AnalyticsJob(Base):
    """Progress of background analytics work (e.g. the rollup watermark)."""

    __tablename__ = "analytics_jobs"

    name: Mapped[str] = mapped_column(String(48), primary_key=True)
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class RecommendationStatus(StrEnum):
    NEW = "new"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    COMPLETED = "completed"


OPEN_RECOMMENDATION_STATUSES = (RecommendationStatus.NEW, RecommendationStatus.ACCEPTED)


class Recommendation(UUIDPrimaryKey, Timestamps, Base):
    """An operational recommendation generated from analytics, with its evidence.

    One open (new or accepted) recommendation per machine and condition (``dedup_key``);
    regeneration refreshes its evidence instead of adding another.
    """

    __tablename__ = "analytics_recommendations"
    __table_args__ = (
        Index(
            "uq_analytics_recommendations_open",
            "asset_id",
            "dedup_key",
            unique=True,
            postgresql_where=text("status IN ('new', 'accepted')"),
        ),
        Index("ix_analytics_recommendations_status_priority", "status", "priority"),
        Index("ix_analytics_recommendations_asset_id", "asset_id"),
    )

    number: Mapped[int] = mapped_column(Integer, Identity(), unique=True)
    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(40))
    dedup_key: Mapped[str] = mapped_column(String(160))
    title: Mapped[str] = mapped_column(String(200))
    rationale: Mapped[str] = mapped_column(Text)  # why it was flagged
    action: Mapped[str] = mapped_column(Text)  # what to do
    severity: Mapped[str] = mapped_column(String(16))  # info | warning | high | critical
    impact: Mapped[str] = mapped_column(String(16))  # low | medium | high
    impact_detail: Mapped[str] = mapped_column(Text)
    confidence: Mapped[str] = mapped_column(String(16))  # low | medium | high
    priority: Mapped[float] = mapped_column(Float)  # higher first
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    simulated: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[RecommendationStatus] = mapped_column(
        str_enum(RecommendationStatus, "recommendation_status")
    )
    status_note: Mapped[str | None] = mapped_column(Text)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("incidents.id", ondelete="SET NULL")
    )
    work_order_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("work_orders.id", ondelete="SET NULL")
    )
    alert_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    anomaly_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    first_detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
