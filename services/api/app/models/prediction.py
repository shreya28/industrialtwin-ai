import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Index, String, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKey


class MachinePrediction(UUIDPrimaryKey, Base):
    """One model output for one machine (kept as history; produced every few minutes)."""

    __tablename__ = "machine_predictions"
    __table_args__ = (
        Index("ix_machine_predictions_asset_id_created_at", "asset_id", "created_at"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # last data minute
    model_version: Mapped[str] = mapped_column(String(32))
    degradation: Mapped[float] = mapped_column(Float)
    failure_risk: Mapped[float] = mapped_column(Float)
    failure_risk_level: Mapped[str] = mapped_column(String(16))
    rul_hours: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[str] = mapped_column(String(16))
    data_completeness: Mapped[float] = mapped_column(Float)
    # [{horizon_min, value, low, high}, ...] in °C and mm/s
    temperature_forecast: Mapped[list[Any]] = mapped_column(JSONB)
    vibration_forecast: Mapped[list[Any]] = mapped_column(JSONB)
