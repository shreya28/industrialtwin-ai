"""Milestone 5 storage: anomaly episodes and drift events."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKey


class MachineAnomaly(UUIDPrimaryKey, Base):
    """One anomaly *episode*: consecutive assessments of a machine that were unusual
    (warning/critical) or raised an investigation alert. Closed when behaviour is normal."""

    __tablename__ = "machine_anomalies"
    __table_args__ = (
        Index("ix_machine_anomalies_asset_id_started_at", "asset_id", "started_at"),
        Index("ix_machine_anomalies_started_at", "started_at"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="CASCADE"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    severity: Mapped[str] = mapped_column(String(16))  # peak: normal | warning | critical
    status: Mapped[str] = mapped_column(
        String(24)
    )  # known_fault | unseen_pattern | uncertain | ...
    category: Mapped[str] = mapped_column(String(32))
    alert: Mapped[bool] = mapped_column(Boolean)  # investigation alert raised during the episode
    assessments: Mapped[int] = mapped_column(Integer)
    model_version: Mapped[str] = mapped_column(String(32))
    # Snapshot at the peak assessment.
    scores: Mapped[dict[str, Any]] = mapped_column(JSONB)
    contributions: Mapped[list[Any]] = mapped_column(JSONB)
    residuals: Mapped[dict[str, Any]] = mapped_column(JSONB)
    reasons: Mapped[list[Any]] = mapped_column(JSONB)
    guard: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    novelty: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class DriftEvent(UUIDPrimaryKey, Base):
    """A detected change: feature distribution, operating profile, sensor behaviour,
    prediction error or (simulation only) concept drift."""

    __tablename__ = "drift_events"
    __table_args__ = (
        Index("ix_drift_events_detected_at", "detected_at"),
        Index("ix_drift_events_asset_id_detected_at", "asset_id", "detected_at"),
    )

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("assets.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(32))
    method: Mapped[str] = mapped_column(String(16))  # psi+ks | adwin
    feature: Mapped[str | None] = mapped_column(String(64))
    statistic: Mapped[float] = mapped_column(Float)
    p_value: Mapped[float | None] = mapped_column(Float)
    severity: Mapped[str] = mapped_column(String(16))  # moderate | major
    recommendation: Mapped[str | None] = mapped_column(String(200))
    model_version: Mapped[str] = mapped_column(String(32))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)
