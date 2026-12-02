"""Milestone 6: saved digital-twin simulation runs (what-if and optimisation).

Every row is a *simulation*: parameters and results come from the digital twin, never
from a machine. Nothing here is sent to a machine.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.mixins import UUIDPrimaryKey

SIMULATION_KINDS = ("what_if", "optimization")


class SimulationRun(UUIDPrimaryKey, Base):
    __tablename__ = "simulation_runs"
    __table_args__ = (
        Index("ix_simulation_runs_asset_id_created_at", "asset_id", "created_at"),
        CheckConstraint("kind IN ('what_if', 'optimization')", name="kind"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("assets.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))
    parameters: Mapped[dict[str, Any]] = mapped_column(JSONB)  # the request, as resolved
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    model_version: Mapped[str | None] = mapped_column(String(32))  # failure-risk model used
