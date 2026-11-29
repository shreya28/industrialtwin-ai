import uuid
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, Date, Float, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.enums import AssetStatus, AssetType
from app.models.mixins import Timestamps, UUIDPrimaryKey, str_enum

if TYPE_CHECKING:
    from app.models.sensor import Sensor
    from app.models.site import Site


class Asset(UUIDPrimaryKey, Timestamps, Base):
    """A physical piece of equipment monitored by the twin."""

    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("site_id", "tag"),
        CheckConstraint(
            "rated_power_kw IS NULL OR rated_power_kw > 0", name="rated_power_positive"
        ),
        CheckConstraint(
            "rated_speed_rpm IS NULL OR rated_speed_rpm > 0", name="rated_speed_positive"
        ),
    )

    # RESTRICT: a site with assets cannot be deleted (API returns 409).
    # No separate index: the (parent, tag) unique constraint's index leads with this column.
    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id", ondelete="RESTRICT"))
    tag: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    asset_type: Mapped[AssetType] = mapped_column(str_enum(AssetType, "asset_type"))
    status: Mapped[AssetStatus] = mapped_column(
        str_enum(AssetStatus, "asset_status"),
        default=AssetStatus.OPERATIONAL,
        server_default=AssetStatus.OPERATIONAL.value,
    )
    manufacturer: Mapped[str | None] = mapped_column(String(120))
    model: Mapped[str | None] = mapped_column(String(120))
    serial_number: Mapped[str | None] = mapped_column(String(120))
    rated_power_kw: Mapped[float | None] = mapped_column(Float)
    rated_speed_rpm: Mapped[float | None] = mapped_column(Float)
    commissioned_on: Mapped[date | None] = mapped_column(Date)

    site: Mapped["Site"] = relationship(back_populates="assets")
    sensors: Mapped[list["Sensor"]] = relationship(back_populates="asset", passive_deletes=True)
