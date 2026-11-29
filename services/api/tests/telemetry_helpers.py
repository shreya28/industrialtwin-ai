"""Small two-machine fleet and message builders for telemetry tests."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from industrialtwin_common.fleet import Fleet
from industrialtwin_common.messages import SimulationTruth, TelemetryMessage

from app.scripts.register_fleet import register

FACTORY = "TEST-PLANT"
NORMAL = {
    "temperature_c": 55.0,
    "vibration_mm_s": 1.2,
    "pressure_bar": 4.0,
    "current_a": 20.0,
    "power_kw": 12.0,
    "rpm": 2900.0,
    "utilization_pct": 70.0,
}

_LIMITS: dict[str, dict[str, float | None]] = {
    "temperature_c": {"warn_high": 70, "alarm_high": 80},
    "vibration_mm_s": {"warn_high": 2.5, "alarm_high": 3.8},
    "pressure_bar": {"alarm_low": 1.8, "warn_low": 2.4, "warn_high": 5.0, "alarm_high": 5.7},
    "current_a": {"warn_high": 31, "alarm_high": 35},
    "power_kw": {"warn_high": 18.5, "alarm_high": 20.7},
    "rpm": {"alarm_low": 1900, "warn_low": 2000, "warn_high": 3080, "alarm_high": 3270},
    "utilization_pct": {},
}


def fleet() -> Fleet:
    def machine(machine_id: str, machine_type: str) -> dict[str, Any]:
        return {
            "machine_id": machine_id,
            "name": f"Test {machine_type} {machine_id}",
            "machine_type": machine_type,
            "manufacturer": "Test Co.",
            "model": "T-1",
            "rated_power_kw": 15,
            "rated_rpm": 2950,
            "rated_pressure_bar": 4.5,
            "speed_control": "vfd",
            "utilization_target": 70,
            "limits": _LIMITS,
        }

    return Fleet.model_validate(
        {
            "factory_id": FACTORY,
            "factory_name": "Test plant",
            "machines": [machine("PMP-1", "pump"), machine("FAN-1", "fan")],
        }
    )


async def register_test_fleet() -> None:
    await register(fleet())


def topic(machine_id: str = "PMP-1", factory: str = FACTORY) -> str:
    return f"industrialtwin/{factory}/{machine_id}/telemetry"


def message(
    machine_id: str = "PMP-1",
    *,
    at: datetime | None = None,
    seconds_ago: float = 0,
    factory: str = FACTORY,
    sim_health: float | None = None,
    **metrics: float | None,
) -> bytes:
    ts = at or datetime.now(UTC) - timedelta(seconds=seconds_ago)
    return TelemetryMessage(
        message_id=uuid.uuid4(),
        factory_id=factory,
        machine_id=machine_id,
        timestamp=ts,
        seq=1,
        metrics={**NORMAL, **metrics},
        sim=SimulationTruth(health=sim_health) if sim_health is not None else None,
    ).to_json()


def raw(**fields: Any) -> bytes:
    return json.dumps(fields).encode()
