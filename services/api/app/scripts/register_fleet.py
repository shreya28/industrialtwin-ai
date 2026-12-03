"""Register a machine fleet (fleet.json) as a site with assets and limit-carrying sensors.

Creates only what is missing and never modifies or deletes existing records, so it is safe
to run repeatedly. Each machine gets one sensor per telemetry metric; the sensor's
warn/alarm thresholds are the machine's operating limits used for state evaluation.

    python -m app.scripts.register_fleet path/to/fleet.json
"""

import argparse
import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path

from industrialtwin_common.fleet import Fleet, MachineSpec, load_fleet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.service import platform_organization
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine, get_sessionmaker
from app.models import METRIC_SENSOR_TYPES, Asset, AssetType, Sensor, Site

logger = logging.getLogger("register_fleet")

# metric -> (sensor tag, display name, unit)
SENSOR_CHANNELS: dict[str, tuple[str, str, str]] = {
    "temperature_c": ("TEMP", "Temperature", "degC"),
    "vibration_mm_s": ("VIB", "Vibration (RMS velocity)", "mm/s"),
    "pressure_bar": ("PRES", "Pressure", "bar"),
    "current_a": ("CURR", "Motor current", "A"),
    "power_kw": ("PWR", "Electrical power", "kW"),
    "rpm": ("RPM", "Shaft speed", "rpm"),
    "utilization_pct": ("UTIL", "Utilization", "%"),
}


@dataclass
class Summary:
    site_created: bool = False
    assets_created: int = 0
    assets_existing: int = 0
    sensors_created: int = 0


async def _site(session: AsyncSession, fleet: Fleet, summary: Summary) -> Site:
    site = await session.scalar(select(Site).where(Site.code == fleet.factory_id))
    if site is None:
        org = await platform_organization(session)
        site = Site(
            organization_id=org.id,
            code=fleet.factory_id,
            name=fleet.factory_name,
            timezone=fleet.timezone,
        )
        session.add(site)
        await session.flush()
        summary.site_created = True
    return site


async def _machine(session: AsyncSession, site: Site, spec: MachineSpec, summary: Summary) -> None:
    asset = await session.scalar(
        select(Asset).where(Asset.site_id == site.id, Asset.tag == spec.machine_id)
    )
    if asset is None:
        asset = Asset(
            site_id=site.id,
            tag=spec.machine_id,
            name=spec.name,
            asset_type=AssetType(spec.machine_type),
            manufacturer=spec.manufacturer,
            model=spec.model,
            rated_power_kw=spec.rated_power_kw,
            rated_speed_rpm=spec.rated_rpm,
        )
        session.add(asset)
        await session.flush()
        summary.assets_created += 1
    else:
        if asset.asset_type.value != spec.machine_type:
            raise SystemExit(
                f"{site.code}/{spec.machine_id} exists as a {asset.asset_type.value}, "
                f"but fleet.json says {spec.machine_type}; refusing to continue"
            )
        summary.assets_existing += 1

    existing_tags = set(
        await session.scalars(select(Sensor.tag).where(Sensor.asset_id == asset.id))
    )
    limits = spec.limits.model_dump()
    for metric, (tag, name, unit) in SENSOR_CHANNELS.items():
        if tag in existing_tags:
            continue
        session.add(
            Sensor(
                asset_id=asset.id,
                tag=tag,
                name=name,
                sensor_type=METRIC_SENSOR_TYPES[metric],
                unit=unit,
                sampling_rate_hz=1.0,
                **limits[metric],
            )
        )
        summary.sensors_created += 1


async def register(fleet: Fleet) -> Summary:
    summary = Summary()
    async with get_sessionmaker()() as session:
        site = await _site(session, fleet, summary)
        for spec in fleet.machines:
            await _machine(session, site, spec, summary)
        await session.commit()
    return summary


async def main(path: Path) -> None:
    configure_logging(get_settings().log_level)
    fleet = load_fleet(path)
    try:
        s = await register(fleet)
    finally:
        await dispose_engine()
    logger.info(
        "Fleet %s: site %s, %d assets created (%d already existed), %d sensors created",
        fleet.factory_id,
        "created" if s.site_created else "already existed",
        s.assets_created,
        s.assets_existing,
        s.sensors_created,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("fleet_file", type=Path, help="Path to fleet.json")
    asyncio.run(main(parser.parse_args().fleet_file))
