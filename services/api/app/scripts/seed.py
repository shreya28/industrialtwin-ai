"""Load SAMPLE configuration data: one demo site, a pump skid and its sensors.

This is fictional demo configuration for development — not real plant data.
It creates no sensor readings; those will come from the simulator (milestone 2).
Idempotent: does nothing if the demo site already exists.

    python -m app.scripts.seed
"""

import asyncio
import logging
from datetime import date

from sqlalchemy import select

from app.auth.service import platform_organization
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine, get_session
from app.models import Asset, AssetType, Sensor, SensorType, Site

logger = logging.getLogger("seed")

DEMO_SITE_CODE = "DEMO"

# Threshold values follow common practice for small centrifugal pumps
# (e.g. ISO 10816-3 vibration zones) and are illustrative only.
ASSETS: list[dict[str, object]] = [
    {
        "tag": "PMP-01",
        "name": "Cooling water pump 1",
        "asset_type": AssetType.PUMP,
        "manufacturer": "Sample Pumps Co.",
        "model": "CP-80",
        "rated_power_kw": 15.0,
        "rated_speed_rpm": 2950.0,
        "commissioned_on": date(2024, 4, 1),
        "sensors": [
            ("VIB-DE", "Pump drive-end vibration", SensorType.VIBRATION, "mm/s", 10.0,
             "Pump bearing, drive end", {"warn_high": 4.5, "alarm_high": 7.1}),
            ("TMP-BRG", "Pump bearing temperature", SensorType.TEMPERATURE, "degC", 1.0,
             "Pump bearing housing", {"warn_high": 80.0, "alarm_high": 95.0}),
            ("PRS-DIS", "Discharge pressure", SensorType.PRESSURE, "bar", 2.0,
             "Discharge flange", {"alarm_low": 1.0, "warn_low": 2.0, "warn_high": 6.0,
                                   "alarm_high": 7.5}),
            ("FLW-01", "Flow rate", SensorType.FLOW, "m3/h", 2.0,
             "Discharge line", {"alarm_low": 10.0, "warn_low": 20.0}),
        ],
    },
    {
        "tag": "MTR-01",
        "name": "Pump 1 drive motor",
        "asset_type": AssetType.MOTOR,
        "manufacturer": "Sample Motors Ltd.",
        "model": "IM-160",
        "rated_power_kw": 15.0,
        "rated_speed_rpm": 2950.0,
        "commissioned_on": date(2024, 4, 1),
        "sensors": [
            ("VIB-NDE", "Motor non-drive-end vibration", SensorType.VIBRATION, "mm/s", 10.0,
             "Motor bearing, non-drive end", {"warn_high": 4.5, "alarm_high": 7.1}),
            ("CUR-A", "Phase A current", SensorType.CURRENT, "A", 2.0,
             "Motor terminal box", {"warn_high": 30.0, "alarm_high": 33.0}),
            ("SPD-01", "Shaft speed", SensorType.SPEED, "rpm", 1.0,
             "Coupling", {"alarm_low": 2700.0, "warn_low": 2850.0, "warn_high": 3050.0,
                          "alarm_high": 3150.0}),
        ],
    },
]  # fmt: skip


async def seed() -> bool:
    """Insert the demo data. Returns False if it already existed."""
    async for session in get_session():
        existing = await session.scalar(select(Site).where(Site.code == DEMO_SITE_CODE))
        if existing is not None:
            return False

        org = await platform_organization(session)
        site = Site(
            organization_id=org.id,
            code=DEMO_SITE_CODE,
            name="Demo plant (sample data)",
            location="Fictional site for development",
            timezone="Asia/Kolkata",
        )
        session.add(site)
        for spec in ASSETS:
            spec = dict(spec)
            sensors = spec.pop("sensors")
            asset = Asset(site=site, **spec)
            session.add(asset)
            for tag, name, sensor_type, unit, rate, mount, thresholds in sensors:  # type: ignore[attr-defined]
                session.add(
                    Sensor(
                        asset=asset,
                        tag=tag,
                        name=name,
                        sensor_type=sensor_type,
                        unit=unit,
                        sampling_rate_hz=rate,
                        mount_point=mount,
                        **thresholds,
                    )
                )
        await session.commit()
    return True


async def main() -> None:
    configure_logging(get_settings().log_level)
    try:
        created = await seed()
    finally:
        await dispose_engine()
    if created:
        logger.info("Seeded sample site %s with %d assets", DEMO_SITE_CODE, len(ASSETS))
    else:
        logger.info("Sample site %s already exists; nothing to do", DEMO_SITE_CODE)


if __name__ == "__main__":
    asyncio.run(main())
