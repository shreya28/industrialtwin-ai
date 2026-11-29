import uuid
from datetime import date, datetime
from typing import Annotated, ClassVar

from pydantic import BaseModel, Field

from app.models.enums import AssetStatus, AssetType
from app.schemas.common import Name, OptionalText120, ORMModel, PatchModel, Tag

PositiveFloat = Annotated[float, Field(gt=0)]


class AssetCreate(BaseModel):
    site_id: uuid.UUID
    tag: Tag
    name: Name
    asset_type: AssetType
    status: AssetStatus = AssetStatus.OPERATIONAL
    manufacturer: OptionalText120 = None
    model: OptionalText120 = None
    serial_number: OptionalText120 = None
    rated_power_kw: PositiveFloat | None = None
    rated_speed_rpm: PositiveFloat | None = None
    commissioned_on: date | None = None


class AssetUpdate(PatchModel):
    """site_id is deliberately absent: assets do not move between sites."""

    required_fields: ClassVar[frozenset[str]] = frozenset({"tag", "name", "asset_type", "status"})

    tag: Tag | None = None
    name: Name | None = None
    asset_type: AssetType | None = None
    status: AssetStatus | None = None
    manufacturer: OptionalText120 = None
    model: OptionalText120 = None
    serial_number: OptionalText120 = None
    rated_power_kw: PositiveFloat | None = None
    rated_speed_rpm: PositiveFloat | None = None
    commissioned_on: date | None = None


class AssetRead(ORMModel):
    id: uuid.UUID
    site_id: uuid.UUID
    tag: str
    name: str
    asset_type: AssetType
    status: AssetStatus
    manufacturer: str | None
    model: str | None
    serial_number: str | None
    rated_power_kw: float | None
    rated_speed_rpm: float | None
    commissioned_on: date | None
    created_at: datetime
    updated_at: datetime
