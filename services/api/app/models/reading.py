import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SensorReading(Base):
    """One sample from one sensor.

    With TimescaleDB this is a hypertable partitioned on ``time`` (see migration 0001);
    without it, a plain table with the same primary key. The composite key
    (sensor_id, time) doubles as the index for per-sensor time-range queries.
    """

    __tablename__ = "sensor_readings"

    sensor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("sensors.id", ondelete="RESTRICT"), primary_key=True
    )
    time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    value: Mapped[float] = mapped_column(Float)
