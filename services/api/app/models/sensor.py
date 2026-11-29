import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, Float, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import SensorType
from app.models.mixins import Timestamps, UUIDPrimaryKey, str_enum

if TYPE_CHECKING:
    from app.models.asset import Asset


class Sensor(UUIDPrimaryKey, Timestamps, Base):
    """A measurement channel on an asset.

    Thresholds must satisfy alarm_low <= warn_low < warn_high <= alarm_high
    (each comparison applies only when both values are set).
    """

    __tablename__ = "sensors"
    __table_args__ = (
        UniqueConstraint("asset_id", "tag"),
        CheckConstraint("sampling_rate_hz > 0", name="sampling_rate_positive"),
        CheckConstraint(
            "alarm_low IS NULL OR warn_low IS NULL OR alarm_low <= warn_low", name="low_order"
        ),
        CheckConstraint(
            "warn_high IS NULL OR alarm_high IS NULL OR warn_high <= alarm_high", name="high_order"
        ),
        CheckConstraint(
            "warn_low IS NULL OR warn_high IS NULL OR warn_low < warn_high", name="warn_order"
        ),
    )

    # RESTRICT: an asset with sensors cannot be deleted (API returns 409).
    # No separate index: the (parent, tag) unique constraint's index leads with this column.
    asset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    tag: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    sensor_type: Mapped[SensorType] = mapped_column(str_enum(SensorType, "sensor_type"))
    unit: Mapped[str] = mapped_column(String(16))
    sampling_rate_hz: Mapped[float] = mapped_column(Float)
    mount_point: Mapped[str | None] = mapped_column(String(120))
    warn_low: Mapped[float | None] = mapped_column(Float)
    alarm_low: Mapped[float | None] = mapped_column(Float)
    warn_high: Mapped[float | None] = mapped_column(Float)
    alarm_high: Mapped[float | None] = mapped_column(Float)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")

    asset: Mapped["Asset"] = relationship(back_populates="sensors")
