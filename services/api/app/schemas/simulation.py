"""Simulation lab (milestone 6). Results are digital-twin simulations, never measurements;
``physical_control`` is always ``"disabled"``."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Scenario = Literal["degradation", "bearing_wear", "overheating", "pressure_drop", "power_surge"]


class OperatingPointIn(BaseModel):
    load_pct: float = Field(ge=20, le=100, description="Utilisation / load, % of rated")
    speed_pct: float | None = Field(
        default=None,
        ge=55,
        le=100,
        description="VFD speed command, % of rated (VFD machines only). None: the drive's "
        "load-following speed curve.",
    )
    ambient_c: float | None = Field(
        default=None, ge=-10, le=50, description="Cooling-air temperature; None: nameplate"
    )


class ConditionIn(BaseModel):
    scenario: Scenario
    intensity: float = Field(default=1.0, ge=0.1, le=3.0)
    start_min: float = Field(default=0, ge=0, le=24 * 60)
    applies_to: Literal["modified", "both"] = "modified"


class WhatIfRequest(BaseModel):
    machine_id: uuid.UUID
    modified: OperatingPointIn
    baseline: OperatingPointIn | None = Field(
        default=None, description="Default: the machine's current operating point"
    )
    condition: ConditionIn | None = None
    horizon_min: int = Field(default=120, ge=10, le=24 * 60)
    start_health: float | None = Field(
        default=None, ge=0.1, le=1.0, description="Default: 1 - latest predicted degradation"
    )
    include_model_outlook: bool = Field(
        default=True, description="Apply the failure-risk model (if one is loaded)"
    )
    seed: int = Field(default=0, ge=0, le=2**31 - 1)
    save: bool = False
    name: str | None = Field(default=None, max_length=120)


class WeightsIn(BaseModel):
    energy: float = Field(default=1.0, ge=0, le=10)
    health: float = Field(default=1.0, ge=0, le=10)
    efficiency: float = Field(default=1.0, ge=0, le=10)
    risk: float = Field(default=1.0, ge=0, le=10)


class OptimizeRequest(BaseModel):
    machine_id: uuid.UUID
    demand_pct: float | None = Field(
        default=None,
        gt=0,
        le=100,
        description="Output the machine must deliver, % of rated. Default: what the current "
        "operating point delivers.",
    )
    weights: WeightsIn = Field(default_factory=WeightsIn)
    current: OperatingPointIn | None = Field(
        default=None, description="Default: the machine's current operating point"
    )
    start_health: float | None = Field(default=None, ge=0.1, le=1.0)
    use_model: bool = Field(
        default=False,
        description=(
            "Score downtime risk with the failure-risk model instead of alarm-limit proximity. "
            "Off by default: on twin runs the model's scores are volatile and disagree with "
            "its live scores, and it is ignored where its inputs leave the training range."
        ),
    )
    save: bool = False
    name: str | None = Field(default=None, max_length=120)


class TwinContext(BaseModel):
    current: dict[str, Any] = Field(description="Operating point the simulation starts from")
    current_source: Literal["latest reading", "nameplate", "request"]
    reading_at: datetime | None
    start_health: float
    health_source: Literal["latest prediction", "nameplate", "request"]
    prediction_at: datetime | None


class SimulationEnvelope(BaseModel):
    simulated: Literal[True] = True
    physical_control: Literal["disabled"] = "disabled"
    note: str


class MachineParameters(SimulationEnvelope):
    machine_id: uuid.UUID
    machine_tag: str
    machine_type: str
    speed_control: Literal["vfd", "fixed"]
    nameplate: dict[str, Any]
    controls: dict[str, Any]
    context: TwinContext
    current_output_pct: float
    rl_policy_available: bool
    model_available: bool


class WhatIfResult(SimulationEnvelope):
    machine_id: uuid.UUID
    machine_tag: str
    context: TwinContext
    horizon_min: int
    result: dict[str, Any]
    model_version: str | None
    run_id: uuid.UUID | None = None


class OptimizeResult(SimulationEnvelope):
    machine_id: uuid.UUID
    machine_tag: str
    context: TwinContext
    demand_pct: float
    weights: WeightsIn
    result: dict[str, Any]
    recommendations: list[dict[str, Any]]
    model_version: str | None
    run_id: uuid.UUID | None = None


class Recommendations(SimulationEnvelope):
    machine_id: uuid.UUID
    machine_tag: str
    context: TwinContext
    demand_pct: float
    items: list[dict[str, Any]]
    weighted_gain_pct: float | None
    model_version: str | None


class RlReport(SimulationEnvelope):
    machine_id: uuid.UUID
    machine_tag: str
    report: dict[str, Any]


class SimulationRunSummary(BaseModel):
    id: uuid.UUID
    machine_id: uuid.UUID
    machine_tag: str | None
    kind: Literal["what_if", "optimization"]
    name: str
    created_at: datetime
    model_version: str | None
    headline: dict[str, Any] = Field(description="Key outcome numbers for lists/comparison")


class SimulationRunOut(SimulationRunSummary):
    simulated: Literal[True] = True
    physical_control: Literal["disabled"] = "disabled"
    parameters: dict[str, Any]
    result: dict[str, Any]
