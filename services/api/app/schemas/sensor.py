import uuid
from datetime import datetime
from typing import Annotated, ClassVar, Self

from pydantic import BaseModel, Field, model_validator

from app.models.enums import SensorType
from app.schemas.common import Name, OptionalText120, ORMModel, PatchModel, Tag

Unit = Annotated[str, Field(min_length=1, max_length=16)]
FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]


class Thresholds(BaseModel):
    warn_low: FiniteFloat | None = None
    alarm_low: FiniteFloat | None = None
    warn_high: FiniteFloat | None = None
    alarm_high: FiniteFloat | None = None


def threshold_errors(t: Thresholds) -> list[str]:
    """Same rules as the DB check constraints on ``sensors``."""
    errors: list[str] = []
    if t.alarm_low is not None and t.warn_low is not None and t.alarm_low > t.warn_low:
        errors.append("alarm_low must be <= warn_low")
    if t.warn_high is not None and t.alarm_high is not None and t.warn_high > t.alarm_high:
        errors.append("warn_high must be <= alarm_high")
    if t.warn_low is not None and t.warn_high is not None and t.warn_low >= t.warn_high:
        errors.append("warn_low must be < warn_high")
    return errors


class SensorCreate(Thresholds):
    asset_id: uuid.UUID
    tag: Tag
    name: Name
    sensor_type: SensorType
    unit: Unit
    sampling_rate_hz: Annotated[float, Field(gt=0, le=100_000)]
    mount_point: OptionalText120 = None
    is_active: bool = True

    @model_validator(mode="after")
    def _check_thresholds(self) -> Self:
        if errors := threshold_errors(self):
            raise ValueError("; ".join(errors))
        return self


class SensorUpdate(PatchModel):
    """asset_id is deliberately absent: sensors do not move between assets.

    Threshold ordering is validated against the merged (stored + patched) values in the route.
    """

    required_fields: ClassVar[frozenset[str]] = frozenset(
        {"tag", "name", "sensor_type", "unit", "sampling_rate_hz", "is_active"}
    )

    tag: Tag | None = None
    name: Name | None = None
    sensor_type: SensorType | None = None
    unit: Unit | None = None
    sampling_rate_hz: Annotated[float, Field(gt=0, le=100_000)] | None = None
    mount_point: OptionalText120 = None
    is_active: bool | None = None
    warn_low: FiniteFloat | None = None
    alarm_low: FiniteFloat | None = None
    warn_high: FiniteFloat | None = None
    alarm_high: FiniteFloat | None = None


class SensorRead(ORMModel):
    id: uuid.UUID
    asset_id: uuid.UUID
    tag: str
    name: str
    sensor_type: SensorType
    unit: str
    sampling_rate_hz: float
    mount_point: str | None
    warn_low: float | None
    alarm_low: float | None
    warn_high: float | None
    alarm_high: float | None
    is_active: bool
    created_at: datetime
    updated_at: datetime


class ReadingPoint(ORMModel):
    time: datetime
    value: float


class ReadingSeries(BaseModel):
    sensor_id: uuid.UUID
    unit: str
    start: datetime
    end: datetime
    count: int
    truncated: bool
    readings: list[ReadingPoint]
