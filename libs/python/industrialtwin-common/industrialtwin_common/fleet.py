"""Machine fleet definition schema (``fleet.json``).

Read by the simulator (to simulate the machines) and by the API's ``register_fleet`` script
(to register them with their operating limits), so each machine is defined exactly once.
"""

import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from industrialtwin_common.topics import validate_id

MachineType = Literal["pump", "motor", "compressor", "fan", "gearbox"]
Positive = Annotated[float, Field(gt=0)]


class Limit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    warn_low: float | None = None
    alarm_low: float | None = None
    warn_high: float | None = None
    alarm_high: float | None = None


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temperature_c: Limit
    vibration_mm_s: Limit
    pressure_bar: Limit
    current_a: Limit
    power_kw: Limit
    rpm: Limit
    utilization_pct: Limit


class MachineSpec(BaseModel):
    """Nameplate data and operating profile for one simulated machine."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    machine_id: str
    name: str
    machine_type: MachineType
    manufacturer: str
    model: str
    # Nameplate
    rated_power_kw: Positive  # shaft power at rated load
    rated_rpm: Positive  # output shaft speed
    rated_pressure_bar: Positive  # discharge (pump/compressor/fan) or lube oil (motor/gearbox)
    voltage_v: Positive = 400
    power_factor: Annotated[float, Field(gt=0, le=1)] = 0.86
    efficiency: Annotated[float, Field(gt=0, le=1)] = 0.92
    # Operating profile
    speed_control: Literal["vfd", "fixed"]
    utilization_target: Annotated[float, Field(ge=5, le=100)]
    utilization_volatility: Annotated[float, Field(ge=0, le=30)] = 8
    ambient_c: float = 30
    full_load_temp_rise_c: Positive = 40
    thermal_time_constant_s: Positive = 300
    base_vibration_mm_s: Positive = 1.5
    initial_health: Annotated[float, Field(ge=0.05, le=1)] = 1.0
    limits: Limits

    @model_validator(mode="after")
    def _check(self) -> "MachineSpec":
        validate_id(self.machine_id, "machine_id")
        return self

    @property
    def affinity_load(self) -> bool:
        """Centrifugal machines: shaft power scales with speed cubed (affinity laws)."""
        return self.machine_type in ("pump", "fan")


class Fleet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    factory_id: str
    factory_name: str
    timezone: str = "UTC"
    machines: list[MachineSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> "Fleet":
        validate_id(self.factory_id, "factory_id")
        ids = [m.machine_id for m in self.machines]
        if len(ids) != len(set(ids)):
            raise ValueError("machine_id values must be unique")
        return self


def load_fleet(path: Path) -> Fleet:
    return Fleet.model_validate(json.loads(path.read_text()))
