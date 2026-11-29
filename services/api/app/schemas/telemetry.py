import uuid
from datetime import datetime
from typing import Annotated, Literal

from industrialtwin_common.messages import Scenario, SimulatorStatus
from pydantic import BaseModel, Field

from app.models.enums import AssetStatus, AssetType, MachineState
from app.schemas.common import ORMModel


class MetricValues(ORMModel):
    temperature_c: float | None
    vibration_mm_s: float | None
    pressure_bar: float | None
    current_a: float | None
    power_kw: float | None
    rpm: float | None
    utilization_pct: float | None


class LatestReading(BaseModel):
    time: datetime
    metrics: MetricValues
    sim_health: float | None = Field(
        default=None,
        description="Simulator ground-truth health 0..1; null for real hardware",
    )


class LimitOut(BaseModel):
    warn_low: float | None
    alarm_low: float | None
    warn_high: float | None
    alarm_high: float | None


class MachineSummary(BaseModel):
    id: uuid.UUID
    machine_id: str = Field(description="Asset tag, as used in MQTT topics")
    factory_id: str = Field(description="Site code, as used in MQTT topics")
    name: str
    machine_type: AssetType
    lifecycle_status: AssetStatus
    state: MachineState
    reasons: list[str]
    state_since: datetime | None
    last_reading_at: datetime | None
    latest: LatestReading | None


class MachineDetail(MachineSummary):
    manufacturer: str | None
    model: str | None
    rated_power_kw: float | None
    rated_speed_rpm: float | None
    limits: dict[str, LimitOut]


class LatestByMachine(BaseModel):
    id: uuid.UUID
    machine_id: str
    factory_id: str
    state: MachineState
    time: datetime
    metrics: MetricValues
    sim_health: float | None = None


class ReadingPoint(MetricValues):
    time: datetime
    state: MachineState | None = Field(description="Null for bucketed (averaged) points")


class MachineReadingSeries(BaseModel):
    id: uuid.UUID
    machine_id: str
    start: datetime
    end: datetime
    bucket_s: int | None
    count: int
    truncated: bool
    readings: list[ReadingPoint]


class StateCounts(BaseModel):
    normal: int = 0
    degraded: int = 0
    warning: int = 0
    critical: int = 0
    offline: int = 0


class IngestStatsOut(BaseModel):
    mqtt_connected: bool
    received: int
    stored: int
    duplicates: int
    rejected_invalid: int
    rejected_unknown_machine: int
    dropped: int
    last_message_at: datetime | None
    websocket_clients: int


class SimulatorSummary(BaseModel):
    online: bool
    running: bool


class DashboardOverview(BaseModel):
    generated_at: datetime
    total_machines: int
    operational_machines: int = Field(description="Machines currently reporting telemetry")
    warning_machines: int
    critical_machines: int
    states: StateCounts
    average_temperature_c: float | None = Field(description="Across reporting machines")
    total_power_kw: float | None = Field(description="Sum across reporting machines")
    ingest: IngestStatsOut
    simulator: SimulatorSummary | None


class SimulatorStatusOut(BaseModel):
    mqtt_connected: bool
    received_at: datetime | None
    status: SimulatorStatus | None


class SimulatorConfigureRequest(BaseModel):
    publish_interval_s: Annotated[float, Field(ge=0.2, le=60)] | None = None
    time_scale: Annotated[float, Field(ge=1, le=600)] | None = None
    enabled_machines: list[str] | None = Field(default=None, max_length=200)


class ScenarioRequest(BaseModel):
    scenario: Scenario
    intensity: float = Field(default=1.0, gt=0, le=3)


class MachineEvent(BaseModel):
    """Something that happened to a machine, derived from its stored readings.

    These are rule-based (state changes and reporting gaps), not ML-detected anomalies.
    """

    time: datetime = Field(description="When the new state started / reporting resumed")
    kind: Literal["state_change", "offline"]
    from_state: MachineState | None
    to_state: MachineState | None
    duration_s: float | None = Field(
        default=None, description="For offline events: how long no telemetry arrived"
    )
