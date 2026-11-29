"""Versioned JSON message schemas exchanged over MQTT."""

import uuid
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated, Final, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from industrialtwin_common.topics import validate_id

TELEMETRY_SCHEMA: Final = "industrialtwin.telemetry.v1"
COMMAND_SCHEMA: Final = "industrialtwin.simulator.command.v1"
STATUS_SCHEMA: Final = "industrialtwin.simulator.status.v1"

# Readings stamped further ahead than this are rejected (clock skew guard).
MAX_FUTURE_SKEW = timedelta(minutes=5)

MachineId = Annotated[str, Field(min_length=1, max_length=32)]


class Scenario(StrEnum):
    """Fault scenarios the simulator can inject. Values are stable API identifiers."""

    OVERHEATING = "overheating"  # gradual cooling failure
    BEARING_WEAR = "bearing_wear"  # mechanical wear -> rising vibration
    PRESSURE_DROP = "pressure_drop"  # sudden leak / loss of prime
    POWER_SURGE = "power_surge"  # unexpected electrical load increase
    COMM_FAILURE = "comm_failure"  # machine stops reporting entirely
    DEGRADATION = "degradation"  # slow, whole-machine efficiency loss
    SENSOR_DISCONNECT = "sensor_disconnect"  # one sensor stops reporting values


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- telemetry ------------------------------------------------------------------------------

# Physical plausibility bounds, not operating limits: values outside these are treated as
# corrupt messages and rejected. Operating limits (warn/alarm) live per machine in the API.
TemperatureC = Annotated[float, Field(ge=-50, le=400, allow_inf_nan=False)]
VibrationMmS = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
PressureBar = Annotated[float, Field(ge=0, le=400, allow_inf_nan=False)]
CurrentA = Annotated[float, Field(ge=0, le=5_000, allow_inf_nan=False)]
PowerKw = Annotated[float, Field(ge=0, le=10_000, allow_inf_nan=False)]
Rpm = Annotated[float, Field(ge=0, le=20_000, allow_inf_nan=False)]
Percent = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]


class Metrics(_Strict):
    """One frame of machine measurements. ``None`` means the sensor reported no value."""

    temperature_c: TemperatureC | None = None
    vibration_mm_s: VibrationMmS | None = None
    pressure_bar: PressureBar | None = None
    current_a: CurrentA | None = None
    power_kw: PowerKw | None = None
    rpm: Rpm | None = None
    utilization_pct: Percent | None = None


METRIC_FIELDS: tuple[str, ...] = tuple(Metrics.model_fields)


# A simulated machine whose health falls to this level has failed (needs maintenance).
# Shared by the simulator's historian (ends a machine "life" there) and the ML labels.
FAILURE_HEALTH: Final = 0.35


class SimulationTruth(_Strict):
    """Ground truth attached by the simulator (absent for real hardware). Useful as ML labels."""

    scenario: Scenario | None = None
    health: float = Field(ge=0, le=1)


class TelemetryMessage(_Strict):
    schema_: Literal["industrialtwin.telemetry.v1"] = Field(
        default=TELEMETRY_SCHEMA, alias="schema"
    )
    message_id: uuid.UUID
    factory_id: str
    machine_id: MachineId
    timestamp: AwareDatetime
    seq: int = Field(ge=0)
    metrics: Metrics
    sim: SimulationTruth | None = None

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    @field_validator("factory_id", "machine_id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        return validate_id(value, "id")

    @field_validator("timestamp")
    @classmethod
    def _utc_not_future(cls, value: datetime) -> datetime:
        value = value.astimezone(UTC)
        if value - datetime.now(UTC) > MAX_FUTURE_SKEW:
            raise ValueError("timestamp is too far in the future")
        return value

    def to_json(self) -> bytes:
        return self.model_dump_json(by_alias=True).encode()


# --- simulator control ----------------------------------------------------------------------


class _Command(_Strict):
    schema_: Literal["industrialtwin.simulator.command.v1"] = Field(
        default=COMMAND_SCHEMA, alias="schema"
    )
    command_id: uuid.UUID = Field(default_factory=uuid.uuid4)

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class StartCommand(_Command):
    action: Literal["start"] = "start"


class StopCommand(_Command):
    action: Literal["stop"] = "stop"


class ConfigureCommand(_Command):
    action: Literal["configure"] = "configure"
    publish_interval_s: float | None = Field(default=None, ge=0.2, le=60)
    time_scale: float | None = Field(default=None, ge=1, le=600)
    enabled_machines: list[MachineId] | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _not_empty(self) -> "ConfigureCommand":
        if (
            self.publish_interval_s is None
            and self.time_scale is None
            and self.enabled_machines is None
        ):
            raise ValueError("configure needs at least one setting")
        return self


class ScenarioCommand(_Command):
    action: Literal["scenario"] = "scenario"
    machine_id: MachineId
    scenario: Scenario
    intensity: float = Field(default=1.0, gt=0, le=3)


class ResetCommand(_Command):
    action: Literal["reset"] = "reset"
    machine_id: MachineId


SimulatorCommand = Annotated[
    StartCommand | StopCommand | ConfigureCommand | ScenarioCommand | ResetCommand,
    Field(discriminator="action"),
]


class MachineSimStatus(_Strict):
    machine_id: MachineId
    name: str
    machine_type: str
    enabled: bool
    health: float = Field(ge=0, le=1)
    scenario: Scenario | None
    scenario_progress: float = Field(ge=0, le=1)


class CommandResult(_Strict):
    command_id: uuid.UUID
    ok: bool
    error: str | None = None


class SimulatorStatus(_Strict):
    schema_: Literal["industrialtwin.simulator.status.v1"] = Field(
        default=STATUS_SCHEMA, alias="schema"
    )
    online: bool
    factory_id: str
    running: bool = False
    publish_interval_s: float = 1.0
    time_scale: float = 1.0
    messages_published: int = 0
    started_at: AwareDatetime | None = None
    updated_at: AwareDatetime
    machines: list[MachineSimStatus] = Field(default_factory=list)
    last_command: CommandResult | None = None

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    def to_json(self) -> bytes:
        return self.model_dump_json(by_alias=True).encode()
