import uuid
from datetime import datetime
from functools import cache
from typing import Annotated, ClassVar
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel

from app.schemas.common import Name, OptionalText300, ORMModel, PatchModel, Tag


@cache
def _timezones() -> frozenset[str]:
    return frozenset(available_timezones())


def _valid_timezone(value: str) -> str:
    if value not in _timezones():
        raise ValueError(f"unknown IANA timezone: {value!r}")
    return value


Timezone = Annotated[str, AfterValidator(_valid_timezone)]


class SiteCreate(BaseModel):
    code: Tag
    name: Name
    location: OptionalText300 = None
    timezone: Timezone = "UTC"


class SiteUpdate(PatchModel):
    required_fields: ClassVar[frozenset[str]] = frozenset({"code", "name", "timezone"})

    code: Tag | None = None
    name: Name | None = None
    location: OptionalText300 = None
    timezone: Timezone | None = None


class SiteRead(ORMModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    code: str
    name: str
    location: str | None
    timezone: str
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
