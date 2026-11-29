import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select

from app.api.deps import PaginationDep, SessionDep, commit, get_or_404, paginate
from app.models import Asset, Sensor, SensorReading, SensorType
from app.schemas.common import Page
from app.schemas.sensor import (
    ReadingPoint,
    ReadingSeries,
    SensorCreate,
    SensorRead,
    SensorUpdate,
    Thresholds,
    threshold_errors,
)
from app.schemas.telemetry import LatestByMachine, MetricValues
from app.telemetry.queries import machine_rows

router = APIRouter(prefix="/sensors", tags=["sensors"])

CONFLICT = "A sensor with this tag already exists on this asset"
IN_USE = "Sensor has recorded readings; deactivate it instead (is_active=false)"

MAX_READINGS_WINDOW = timedelta(days=7)
DEFAULT_READINGS_WINDOW = timedelta(hours=1)


@router.get("", response_model=Page[SensorRead])
async def list_sensors(
    session: SessionDep,
    page: PaginationDep,
    asset_id: uuid.UUID | None = None,
    sensor_type: SensorType | None = None,
    is_active: bool | None = None,
) -> Page[SensorRead]:
    stmt = select(Sensor).order_by(Sensor.tag, Sensor.id)
    if asset_id:
        stmt = stmt.where(Sensor.asset_id == asset_id)
    if sensor_type:
        stmt = stmt.where(Sensor.sensor_type == sensor_type)
    if is_active is not None:
        stmt = stmt.where(Sensor.is_active == is_active)
    items, total = await paginate(session, stmt, page)
    return Page(
        items=[SensorRead.model_validate(s) for s in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


# Declared before "/{sensor_id}" so "latest" is not parsed as a sensor id.
@router.get("/latest", response_model=list[LatestByMachine])
async def latest_readings(
    session: SessionDep,
    factory_id: Annotated[str | None, Query(max_length=32)] = None,
) -> list[LatestByMachine]:
    """The most recent telemetry frame from every machine that has reported."""
    rows = await machine_rows(session, factory_id=factory_id)
    return [
        LatestByMachine(
            id=r.asset.id,
            machine_id=r.asset.tag,
            factory_id=r.factory_id,
            state=r.effective_state,
            time=r.latest.time,
            metrics=MetricValues.model_validate(r.latest),
            sim_health=r.latest.sim_health,
        )
        for r in rows
        if r.latest is not None
    ]


@router.post("", response_model=SensorRead, status_code=status.HTTP_201_CREATED)
async def create_sensor(body: SensorCreate, session: SessionDep) -> Sensor:
    if await session.get(Asset, body.asset_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "asset_id does not exist")
    sensor = Sensor(**body.model_dump())
    session.add(sensor)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(sensor)
    return sensor


@router.get("/{sensor_id}", response_model=SensorRead)
async def get_sensor(sensor_id: uuid.UUID, session: SessionDep) -> Sensor:
    return await get_or_404(session, Sensor, sensor_id)


@router.patch("/{sensor_id}", response_model=SensorRead)
async def update_sensor(sensor_id: uuid.UUID, body: SensorUpdate, session: SessionDep) -> Sensor:
    sensor = await get_or_404(session, Sensor, sensor_id)
    changes = body.changes()

    # Validate thresholds against the merged result, not just the patch.
    merged = Thresholds.model_validate(
        {
            f: changes.get(f, getattr(sensor, f))
            for f in ("warn_low", "alarm_low", "warn_high", "alarm_high")
        }
    )
    if errors := threshold_errors(merged):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "; ".join(errors))

    for field, value in changes.items():
        setattr(sensor, field, value)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(sensor)
    return sensor


@router.delete("/{sensor_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_sensor(sensor_id: uuid.UUID, session: SessionDep) -> Response:
    sensor = await get_or_404(session, Sensor, sensor_id)
    await session.delete(sensor)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{sensor_id}/readings", response_model=ReadingSeries)
async def get_readings(
    sensor_id: uuid.UUID,
    session: SessionDep,
    start: Annotated[datetime | None, Query(description="Inclusive. Default: end - 1 hour")] = None,
    end: Annotated[datetime | None, Query(description="Exclusive. Default: now")] = None,
    limit: Annotated[int, Query(ge=1, le=10_000)] = 1_000,
) -> ReadingSeries:
    """Raw readings for one sensor in a time window (max 7 days), oldest first."""
    sensor = await get_or_404(session, Sensor, sensor_id)

    end = _aware(end) if end else datetime.now(UTC)
    start = _aware(start) if start else end - DEFAULT_READINGS_WINDOW
    if start >= end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "start must be before end")
    if end - start > MAX_READINGS_WINDOW:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "time window cannot exceed 7 days"
        )

    stmt = (
        select(SensorReading)
        .where(
            SensorReading.sensor_id == sensor_id,
            SensorReading.time >= start,
            SensorReading.time < end,
        )
        .order_by(SensorReading.time)
        .limit(limit + 1)  # one extra row tells us whether the result was cut off
    )
    rows = list(await session.scalars(stmt))
    truncated = len(rows) > limit
    rows = rows[:limit]
    return ReadingSeries(
        sensor_id=sensor.id,
        unit=sensor.unit,
        start=start,
        end=end,
        count=len(rows),
        truncated=truncated,
        readings=[ReadingPoint.model_validate(r) for r in rows],
    )


def _aware(value: datetime) -> datetime:
    """Treat naive timestamps as UTC so comparisons against timestamptz are unambiguous."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)
