import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Float, ForeignKey, Index, String, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import MachineState
from app.models.mixins import str_enum


class MachineReading(Base):
    """One telemetry frame from one machine (wide row: all metrics at one instant).

    TimescaleDB hypertable when available (migration 0002). The (asset_id, time) primary
    key is both the per-machine time-range index and the de-duplication key: a redelivered
    MQTT message carries the same timestamp and is ignored on insert.
    """

    __tablename__ = "machine_readings"
    __table_args__ = (
        # Milestone 9: finds readings that arrived since the last analytics rollup. BRIN
        # suits insert-ordered time stamps and stays tiny on a large table.
        Index("ix_machine_readings_received_at", "received_at", postgresql_using="brin"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assets.id", ondelete="RESTRICT"), primary_key=True
    )
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    # The publisher's message_id. Not unique-indexed: hypertable unique indexes must
    # include the time column, which the primary key already covers.
    id: Mapped[uuid.UUID] = mapped_column(Uuid)
    seq: Mapped[int | None] = mapped_column(BigInteger)
    temperature_c: Mapped[float | None] = mapped_column(Float)
    vibration_mm_s: Mapped[float | None] = mapped_column(Float)
    pressure_bar: Mapped[float | None] = mapped_column(Float)
    current_a: Mapped[float | None] = mapped_column(Float)
    power_kw: Mapped[float | None] = mapped_column(Float)
    rpm: Mapped[float | None] = mapped_column(Float)
    utilization_pct: Mapped[float | None] = mapped_column(Float)
    # State evaluated when the reading arrived — history for dashboards and ML labels.
    state: Mapped[MachineState] = mapped_column(str_enum(MachineState, "machine_state"))
    # Simulator ground truth (NULL for real hardware).
    sim_scenario: Mapped[str | None] = mapped_column(String(32))
    sim_health: Mapped[float | None] = mapped_column(Float)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class MachineStateRecord(Base):
    """Current operational state of each machine (one row per asset, upserted)."""

    __tablename__ = "machine_states"

    asset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[MachineState] = mapped_column(str_enum(MachineState, "machine_state"))
    reasons: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    state_since: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_reading_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
