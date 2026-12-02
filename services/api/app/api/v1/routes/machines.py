"""Machines: assets viewed through their live telemetry and operational state."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import Interval, func, literal, literal_column, select

from app.api.access import AccessDep
from app.api.deps import PaginationDep, SessionDep
from app.core.config import get_settings
from app.models import AssetType, MachineReading, MachineState
from app.schemas.common import Page
from app.schemas.telemetry import (
    MachineDetail,
    MachineEvent,
    MachineReadingSeries,
    MachineSummary,
    ReadingPoint,
)
from app.telemetry.queries import detail, machine_rows, summary

router = APIRouter(prefix="/machines", tags=["machines"])

MAX_WINDOW = timedelta(days=7)
DEFAULT_WINDOW = timedelta(minutes=15)
METRIC_COLUMNS = (
    "temperature_c",
    "vibration_mm_s",
    "pressure_bar",
    "current_a",
    "power_kw",
    "rpm",
    "utilization_pct",
)


@router.get("", response_model=Page[MachineSummary])
async def list_machines(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    factory_id: Annotated[str | None, Query(max_length=32)] = None,
    site_id: uuid.UUID | None = None,
    machine_type: AssetType | None = None,
    state: MachineState | None = None,
) -> Page[MachineSummary]:
    """Machines with their current state and latest reading. A machine that has never
    reported is OFFLINE."""
    rows = await machine_rows(
        session,
        factory_id=factory_id,
        machine_type=machine_type,
        site_ids=access.site_scope(site_id),
    )
    if state is not None:
        rows = [r for r in rows if r.effective_state is state]
    window = rows[page.offset : page.offset + page.limit]
    return Page(
        items=[summary(r) for r in window],
        total=len(rows),
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/{machine_id}", response_model=MachineDetail)
async def get_machine(
    machine_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> MachineDetail:
    rows = await machine_rows(
        session, asset_id=machine_id, with_sensors=True, site_ids=access.site_ids
    )
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")
    return detail(rows[0])


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@router.get("/{machine_id}/readings", response_model=MachineReadingSeries)
async def get_machine_readings(
    machine_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    start: Annotated[datetime | None, Query(description="Inclusive. Default end - 15 min")] = None,
    end: Annotated[datetime | None, Query(description="Exclusive. Default now")] = None,
    bucket_s: Annotated[
        int | None,
        Query(ge=1, le=86_400, description="Average into buckets of this many seconds"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=5_000)] = 2_000,
) -> MachineReadingSeries:
    """Historical readings, oldest first. Use ``bucket_s`` for long windows (charts)."""
    rows = await machine_rows(session, asset_id=machine_id, site_ids=access.site_ids)
    if not rows:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")
    tag = rows[0].asset.tag

    end = _aware(end) if end else datetime.now(UTC)
    start = _aware(start) if start else end - DEFAULT_WINDOW
    if start >= end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start must be before end")
    if end - start > MAX_WINDOW:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "time window cannot exceed 7 days"
        )

    in_window = (
        MachineReading.asset_id == machine_id,
        MachineReading.time >= start,
        MachineReading.time < end,
    )
    points: list[ReadingPoint]
    if bucket_s is None:
        raw = await session.scalars(
            select(MachineReading).where(*in_window).order_by(MachineReading.time).limit(limit + 1)
        )
        records = list(raw)
        points = [ReadingPoint.model_validate(r) for r in records[:limit]]
        truncated = len(records) > limit
    else:
        # date_bin is core PostgreSQL (14+), so this works with or without TimescaleDB.
        bucket = func.date_bin(
            literal(timedelta(seconds=bucket_s), Interval()),
            MachineReading.time,
            literal_column("TIMESTAMPTZ '2000-01-01'"),
        ).label("bucket")
        stmt = (
            select(bucket, *(func.avg(getattr(MachineReading, c)).label(c) for c in METRIC_COLUMNS))
            .where(*in_window)
            .group_by(bucket)
            .order_by(bucket)
            .limit(limit + 1)
        )
        buckets = (await session.execute(stmt)).mappings().all()
        truncated = len(buckets) > limit
        points = [
            ReadingPoint(time=b["bucket"], state=None, **{c: b[c] for c in METRIC_COLUMNS})
            for b in buckets[:limit]
        ]

    return MachineReadingSeries(
        id=machine_id,
        machine_id=tag,
        start=start,
        end=end,
        bucket_s=bucket_s,
        count=len(points),
        truncated=truncated,
        readings=points,
    )


@router.get("/{machine_id}/events", response_model=list[MachineEvent])
async def get_machine_events(
    machine_id: uuid.UUID,
    session: SessionDep,
    access: AccessDep,
    hours: Annotated[int, Query(ge=1, le=168, description="How far back to look")] = 24,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
) -> list[MachineEvent]:
    """Recent state changes and offline periods, newest first, derived from stored readings.

    An offline period is a gap between consecutive readings longer than the staleness
    threshold (``MACHINE_STALE_AFTER_S``). Rule-based events, not ML anomaly detection.
    """
    if not await machine_rows(session, asset_id=machine_id, site_ids=access.site_ids):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")

    since = datetime.now(UTC) - timedelta(hours=hours)
    window = (
        select(
            MachineReading.time,
            MachineReading.state,
            func.lag(MachineReading.state).over(order_by=MachineReading.time).label("prev_state"),
            func.lag(MachineReading.time).over(order_by=MachineReading.time).label("prev_time"),
        )
        .where(MachineReading.asset_id == machine_id, MachineReading.time >= since)
        .subquery()
    )
    gap_s = func.extract("epoch", window.c.time - window.c.prev_time)
    stale_after = get_settings().machine_stale_after_s
    stmt = (
        select(window.c.time, window.c.state, window.c.prev_state, gap_s.label("gap_s"))
        .where(
            window.c.prev_state.is_not(None),
            (window.c.state != window.c.prev_state) | (gap_s > stale_after),
        )
        .order_by(window.c.time.desc())
        .limit(limit)
    )
    events: list[MachineEvent] = []
    for row in (await session.execute(stmt)).mappings():
        state = MachineState(row["state"])
        prev = MachineState(row["prev_state"])
        gap = float(row["gap_s"])
        if gap > stale_after:
            events.append(
                MachineEvent(
                    time=row["time"],
                    kind="offline",
                    from_state=prev,
                    to_state=state,
                    duration_s=round(gap, 1),
                )
            )
        else:
            events.append(
                MachineEvent(time=row["time"], kind="state_change", from_state=prev, to_state=state)
            )
    return events[:limit]
