"""What an analytics request covers: machines (within the caller's sites), a time range and
a period size. Every analytics endpoint resolves its filters here, so access rules, range
limits and bucket alignment are identical for the dashboard, the CSV exports and reports.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.rollup import bucket_floor
from app.api.access import Access
from app.models import Asset, AssetType, Site
from app.models.analytics import ROLLUP_MINUTES

Granularity = Literal["hour", "day", "week", "month"]

MAX_RANGE = timedelta(days=366)
MAX_HOURLY_RANGE = timedelta(days=31)
DEFAULT_RANGE = timedelta(days=7)
MIN_RANGE = timedelta(minutes=ROLLUP_MINUTES)


@dataclass(frozen=True)
class MachineInfo:
    id: uuid.UUID
    tag: str
    name: str
    machine_type: str
    site_id: uuid.UUID
    site_code: str
    site_name: str
    timezone: str
    rated_power_kw: float | None


@dataclass(frozen=True)
class Scope:
    start: datetime  # aligned to a 15-minute bucket (UTC)
    end: datetime  # exclusive, aligned
    granularity: Granularity
    timezone: str  # periods are local to this zone
    machines: tuple[MachineInfo, ...]
    site_ids: tuple[uuid.UUID, ...]
    notes: tuple[str, ...]

    @property
    def ids(self) -> list[uuid.UUID]:
        return [m.id for m in self.machines]

    @property
    def by_id(self) -> dict[uuid.UUID, MachineInfo]:
        return {m.id: m for m in self.machines}


@dataclass(frozen=True)
class Filters:
    start: datetime | None
    end: datetime | None
    site_id: list[uuid.UUID]
    machine_type: list[AssetType]
    machine_id: list[uuid.UUID]
    granularity: Granularity | None
    include_archived: bool


def filters(
    start: Annotated[datetime | None, Query(description="Default: 7 days before end")] = None,
    end: Annotated[datetime | None, Query(description="Default: now")] = None,
    site_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    machine_type: Annotated[list[AssetType] | None, Query()] = None,
    machine_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    granularity: Annotated[
        Granularity | None, Query(description="Default: chosen from the range length")
    ] = None,
    include_archived: bool = False,
) -> Filters:
    return Filters(
        start,
        end,
        site_id or [],
        machine_type or [],
        machine_id or [],
        granularity,
        include_archived,
    )


FiltersDep = Annotated[Filters, Depends(filters)]


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def auto_granularity(span: timedelta) -> Granularity:
    if span <= timedelta(hours=48):
        return "hour"
    if span <= timedelta(days=92):
        return "day"
    if span <= timedelta(days=183):
        return "week"
    return "month"


def time_range(f: Filters, now: datetime) -> tuple[datetime, datetime, Granularity]:
    end = _aware(f.end) if f.end else now
    start = _aware(f.start) if f.start else end - DEFAULT_RANGE
    # Align outward to whole 15-minute buckets (the rollup resolution).
    start = bucket_floor(start)
    aligned_end = bucket_floor(end)
    end = aligned_end if aligned_end == end else aligned_end + timedelta(minutes=ROLLUP_MINUTES)
    span = end - start
    if span < MIN_RANGE:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start must be before end")
    if span > MAX_RANGE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "The range can be at most 366 days"
        )
    granularity = f.granularity or auto_granularity(span)
    if granularity == "hour" and span > MAX_HOURLY_RANGE:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Hourly periods are limited to 31 days; choose day, week or month",
        )
    return start, end, granularity


async def resolve(
    session: AsyncSession, access: Access, f: Filters, *, now: datetime | None = None
) -> Scope:
    """Machines the caller may see that match the filters. A site or machine the caller can't
    reach is a 404, exactly as elsewhere in the API."""
    now = now or datetime.now(UTC)
    start, end, granularity = time_range(f, now)
    sites = set(access.site_ids)
    for sid in f.site_id:
        access.require_site(sid)
    if f.site_id:
        sites &= set(f.site_id)
    if not f.include_archived:
        explicit = set(f.site_id)
        sites = {s for s in sites if not access.sites[s].archived or s in explicit}
    stmt = (
        select(Asset, Site)
        .join(Site, Site.id == Asset.site_id)
        .where(Asset.site_id.in_(sites))
        .order_by(Site.code, Asset.tag)
    )
    if f.machine_type:
        stmt = stmt.where(Asset.asset_type.in_(f.machine_type))
    if f.machine_id:
        stmt = stmt.where(Asset.id.in_(f.machine_id))
    rows = (await session.execute(stmt)).all()
    if f.machine_id:
        visible = set(
            await session.scalars(
                select(Asset.id).where(
                    Asset.id.in_(f.machine_id), Asset.site_id.in_(access.site_ids)
                )
            )
        )
        if any(mid not in visible for mid in f.machine_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")
    machines = tuple(
        MachineInfo(
            id=a.id,
            tag=a.tag,
            name=a.name,
            machine_type=a.asset_type.value,
            site_id=s.id,
            site_code=s.code,
            site_name=s.name,
            timezone=s.timezone or "UTC",
            rated_power_kw=a.rated_power_kw,
        )
        for a, s in rows
    )
    zones = {m.timezone for m in machines}
    notes: list[str] = []
    if len(zones) == 1:
        timezone = zones.pop()
    else:
        timezone = "UTC"
        if len(zones) > 1 and granularity != "hour":
            notes.append(
                "The selected sites are in different time zones; days, weeks and months are "
                "UTC periods. Select one site for local periods."
            )
    return Scope(
        start=start,
        end=end,
        granularity=granularity,
        timezone=timezone,
        machines=machines,
        site_ids=tuple(sorted({m.site_id for m in machines})),
        notes=tuple(notes),
    )


async def site_scope(
    session: AsyncSession, site: Site, start: datetime, end: datetime, granularity: Granularity
) -> Scope:
    """Every machine of one site, for background jobs (no caller; the job acts per site)."""
    assets = (
        await session.scalars(select(Asset).where(Asset.site_id == site.id).order_by(Asset.tag))
    ).all()
    tz = site.timezone or "UTC"
    machines = tuple(
        MachineInfo(
            id=a.id,
            tag=a.tag,
            name=a.name,
            machine_type=a.asset_type.value,
            site_id=site.id,
            site_code=site.code,
            site_name=site.name,
            timezone=tz,
            rated_power_kw=a.rated_power_kw,
        )
        for a in assets
    )
    return Scope(
        start=bucket_floor(start),
        end=bucket_floor(end),
        granularity=granularity,
        timezone=tz,
        machines=machines,
        site_ids=(site.id,),
        notes=(),
    )
