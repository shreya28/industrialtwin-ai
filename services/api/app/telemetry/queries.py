"""Read-side queries for machines and their latest telemetry."""

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.models import Asset, AssetType, MachineReading, MachineState, MachineStateRecord, Site
from app.schemas.telemetry import (
    LatestReading,
    LimitOut,
    MachineDetail,
    MachineSummary,
    MetricValues,
)
from app.telemetry.registry import limits_from_sensors

NEVER_REPORTED = "no telemetry received yet"


@dataclass(frozen=True)
class MachineRow:
    asset: Asset
    factory_id: str
    state: MachineStateRecord | None
    latest: MachineReading | None

    @property
    def effective_state(self) -> MachineState:
        return self.state.state if self.state else MachineState.OFFLINE


async def machine_rows(
    session: AsyncSession,
    *,
    asset_id: uuid.UUID | None = None,
    factory_id: str | None = None,
    machine_type: AssetType | None = None,
    with_sensors: bool = False,
    site_ids: Collection[uuid.UUID] | None = None,
) -> list[MachineRow]:
    # LATERAL: for each asset, the newest reading via the (asset_id, time) primary key.
    latest_q = (
        select(MachineReading)
        .where(MachineReading.asset_id == Asset.id)
        .order_by(MachineReading.time.desc())
        .limit(1)
        .lateral("latest")
    )
    latest = aliased(MachineReading, latest_q)
    stmt = (
        select(Asset, Site.code, MachineStateRecord, latest)
        .join(Site, Asset.site_id == Site.id)
        .outerjoin(MachineStateRecord, MachineStateRecord.asset_id == Asset.id)
        .outerjoin(latest, true())
        .order_by(Site.code, Asset.tag)
    )
    if with_sensors:
        stmt = stmt.options(selectinload(Asset.sensors))
    if asset_id is not None:
        stmt = stmt.where(Asset.id == asset_id)
    if factory_id is not None:
        stmt = stmt.where(Site.code == factory_id)
    if site_ids is not None:
        stmt = stmt.where(Asset.site_id.in_(site_ids))
    if machine_type is not None:
        stmt = stmt.where(Asset.asset_type == machine_type)
    result = await session.execute(stmt)
    return [MachineRow(a, code, st, lr) for a, code, st, lr in result]


def summary(row: MachineRow) -> MachineSummary:
    st = row.state
    latest = None
    if row.latest is not None:
        latest = LatestReading(
            time=row.latest.time,
            metrics=MetricValues.model_validate(row.latest),
            sim_health=row.latest.sim_health,
        )
    return MachineSummary(
        id=row.asset.id,
        machine_id=row.asset.tag,
        factory_id=row.factory_id,
        name=row.asset.name,
        machine_type=row.asset.asset_type,
        lifecycle_status=row.asset.status,
        state=row.effective_state,
        reasons=list(st.reasons) if st else [NEVER_REPORTED],
        state_since=st.state_since if st else None,
        last_reading_at=st.last_reading_at if st else None,
        latest=latest,
    )


def detail(row: MachineRow) -> MachineDetail:
    a = row.asset
    limits = {
        metric: LimitOut(
            warn_low=lim.warn_low,
            alarm_low=lim.alarm_low,
            warn_high=lim.warn_high,
            alarm_high=lim.alarm_high,
        )
        for metric, lim in limits_from_sensors(list(a.sensors)).items()
    }
    return MachineDetail(
        **summary(row).model_dump(),
        manufacturer=a.manufacturer,
        model=a.model,
        rated_power_kw=a.rated_power_kw,
        rated_speed_rpm=a.rated_speed_rpm,
        limits=limits,
    )
