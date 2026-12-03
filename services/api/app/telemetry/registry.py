"""In-memory map from MQTT identities to registered machines and their limits.

A telemetry topic names ``factory_id`` (= site code) and ``machine_id`` (= asset tag). Only
registered machines are accepted: unknown devices are rejected, never auto-created.
"""

import logging
import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.session import get_sessionmaker
from app.models import METRIC_SENSOR_TYPES, Asset, Sensor, Site
from app.telemetry.state import Limit

logger = logging.getLogger(__name__)

_SENSOR_TYPE_TO_METRIC = {v: k for k, v in METRIC_SENSOR_TYPES.items()}


@dataclass(frozen=True)
class MachineInfo:
    asset_id: uuid.UUID
    factory_id: str
    machine_id: str
    name: str
    machine_type: str
    limits: dict[str, Limit] = field(default_factory=dict)
    # Milestone 11: lets external sources be held to their own organization and site.
    site_id: uuid.UUID | None = None
    organization_id: uuid.UUID | None = None


def limits_from_sensors(sensors: list[Sensor]) -> dict[str, Limit]:
    """Operating limits per telemetry metric, taken from the machine's active sensors."""
    limits: dict[str, Limit] = {}
    for sensor in sorted(sensors, key=lambda s: s.tag):
        metric = _SENSOR_TYPE_TO_METRIC.get(sensor.sensor_type)
        if metric is None or not sensor.is_active or metric in limits:
            continue
        limits[metric] = Limit(
            warn_low=sensor.warn_low,
            alarm_low=sensor.alarm_low,
            warn_high=sensor.warn_high,
            alarm_high=sensor.alarm_high,
        )
    return limits


class MachineRegistry:
    def __init__(self, *, min_refresh_interval_s: float = 10.0) -> None:
        self._by_key: dict[tuple[str, str], MachineInfo] = {}
        self._by_id: dict[uuid.UUID, MachineInfo] = {}
        self._min_refresh = min_refresh_interval_s
        self._last_refresh = float("-inf")

    def __len__(self) -> int:
        return len(self._by_key)

    async def refresh(self) -> None:
        async with get_sessionmaker()() as session:
            rows = await session.execute(
                select(Asset, Site.code, Site.organization_id)
                .join(Site, Asset.site_id == Site.id)
                .where(Site.archived_at.is_(None))  # archived sites stop ingesting
                .options(selectinload(Asset.sensors))
            )
            machines = [
                MachineInfo(
                    asset_id=asset.id,
                    factory_id=code,
                    machine_id=asset.tag,
                    name=asset.name,
                    machine_type=asset.asset_type.value,
                    limits=limits_from_sensors(list(asset.sensors)),
                    site_id=asset.site_id,
                    organization_id=org_id,
                )
                for asset, code, org_id in rows
            ]
        self._by_key = {(m.factory_id, m.machine_id): m for m in machines}
        self._by_id = {m.asset_id: m for m in machines}
        self._last_refresh = time.monotonic()
        logger.info("Machine registry loaded: %d machines", len(machines))

    async def resolve(self, factory_id: str, machine_id: str) -> MachineInfo | None:
        """Look up a machine; reload from the database on a miss, at most every N seconds."""
        found = self._by_key.get((factory_id, machine_id))
        if found is None and time.monotonic() - self._last_refresh >= self._min_refresh:
            await self.refresh()
            found = self._by_key.get((factory_id, machine_id))
        return found

    def get(self, asset_id: uuid.UUID) -> MachineInfo | None:
        return self._by_id.get(asset_id)

    def all(self) -> list[MachineInfo]:
        return list(self._by_id.values())
