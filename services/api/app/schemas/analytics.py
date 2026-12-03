"""Milestone 9: analytics, insights, recommendations and reports."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.analytics import RecommendationStatus

DataSource = Literal["simulated", "real", "mixed", "none"]


class SiteBrief(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class ScopeOut(BaseModel):
    start: datetime
    end: datetime
    granularity: Literal["hour", "day", "week", "month"]
    timezone: str
    sites: list[SiteBrief]
    machines: int
    data_through: datetime = Field(description="Rollups include readings up to this time")
    notes: list[str]


class MachineRef(BaseModel):
    machine_id: uuid.UUID
    tag: str
    name: str
    machine_type: str
    site_id: uuid.UUID
    site_code: str


# --- energy ----------------------------------------------------------------------------------


class EnergyFigures(BaseModel):
    energy_kwh: float
    avg_power_kw: float | None
    peak_power_kw: float | None = Field(description="Highest 1-minute average")
    coverage_pct: float | None = Field(description="Minutes with a power reading / observed")
    data_source: DataSource


class EnergyPeriod(BaseModel):
    start: datetime
    end: datetime
    energy_kwh: float
    avg_power_kw: float | None
    peak_power_kw: float | None
    coverage_pct: float | None


class EnergySite(SiteBrief, EnergyFigures):
    machines: int
    share_pct: float | None
    series_kwh: list[float]


class EnergyMachine(MachineRef, EnergyFigures):
    share_pct: float | None
    kwh_per_running_hour: float | None
    load_pct: float | None
    running_hours: float
    rated_power_kw: float | None
    avg_power_pct_of_rated: float | None


class HourProfile(BaseModel):
    hour: int = Field(ge=0, le=23, description="Local hour of day")
    avg_power_kw: float | None
    energy_kwh: float


class PeakHour(BaseModel):
    start: datetime
    energy_kwh: float


class EnergyReport(BaseModel):
    scope: ScopeOut
    totals: EnergyFigures
    series: list[EnergyPeriod]
    by_site: list[EnergySite]
    by_machine: list[EnergyMachine]
    hourly_profile: list[HourProfile]
    peak_hours: list[PeakHour]
    assumptions: list[str]


# --- operations ------------------------------------------------------------------------------


class OpsFigures(BaseModel):
    observed_hours: float
    uptime_hours: float
    downtime_hours: float
    running_hours: float
    idle_hours: float
    availability_pct: float | None
    utilization_pct: float | None = Field(description="Running time / uptime")
    load_pct: float | None = Field(description="Mean reported utilization while reporting")
    degraded_hours: float
    abnormal_hours: float = Field(description="Time in warning or critical state")
    avg_health_pct: float | None = Field(description="Simulator ground truth; null for hardware")
    data_source: DataSource


class Reliability(BaseModel):
    incidents_opened: int
    failures: int = Field(description="High or critical incidents opened in the range")
    critical_alerts: int
    mtbf_hours: float | None
    mtbf_note: str | None
    mttr_hours: float | None
    mttr_note: str | None
    work_orders_created: int
    work_orders_completed: int
    open_work_orders: int
    overdue_work_orders: int
    mean_repair_hours: float | None = Field(description="Work orders: started → completed")


class HealthTrend(BaseModel):
    predictions: int
    degradation_start: float | None
    degradation_end: float | None
    degradation_change: float | None
    slope_per_day: float | None
    r2: float | None
    latest_failure_risk: float | None
    latest_failure_risk_level: str | None
    latest_rul_hours: float | None


class OpsMachine(MachineRef):
    figures: OpsFigures
    reliability: Reliability
    health: HealthTrend


class OpsSite(SiteBrief):
    machines: int
    figures: OpsFigures
    reliability: Reliability


class OpsPeriod(BaseModel):
    start: datetime
    end: datetime
    availability_pct: float | None
    utilization_pct: float | None
    downtime_hours: float
    abnormal_hours: float
    avg_health_pct: float | None
    avg_degradation: float | None
    failures: int
    work_orders_completed: int


class OperationsReport(BaseModel):
    scope: ScopeOut
    totals: OpsFigures
    reliability: Reliability
    series: list[OpsPeriod]
    by_site: list[OpsSite]
    by_machine: list[OpsMachine]
    machines_total: int
    limit: int
    offset: int
    assumptions: list[str]


# --- insights and recommendations ------------------------------------------------------------

Severity = Literal["info", "warning", "high", "critical"]
Level = Literal["low", "medium", "high"]


class Insight(MachineRef):
    key: str
    kind: str
    severity: Severity
    title: str
    explanation: str = Field(description="Why it was flagged")
    evidence: dict[str, Any]
    confidence: Level
    simulated: bool
    baseline_start: datetime | None
    baseline_end: datetime | None
    related_alerts: list[dict[str, Any]]
    related_anomalies: list[dict[str, Any]]
    already_alerted: bool = Field(description="An open alert already covers this condition")


class InsightsReport(BaseModel):
    scope: ScopeOut
    baseline_days: int
    insights: list[Insight]
    checked: dict[str, int] = Field(description="Machines each rule could evaluate")
    skipped: list[dict[str, Any]] = Field(description="Machines/rules without enough data")


class LinkRef(BaseModel):
    id: uuid.UUID
    number: int
    title: str
    status: str


class RecommendationOut(MachineRef):
    id: uuid.UUID
    number: int
    kind: str
    title: str
    rationale: str
    action: str
    severity: Severity
    impact: Level
    impact_detail: str
    confidence: Level
    priority: float
    evidence: dict[str, Any]
    simulated: bool
    status: RecommendationStatus
    status_note: str | None
    decided_by: str | None
    decided_at: datetime | None
    completed_at: datetime | None
    incident: LinkRef | None
    work_order: LinkRef | None
    alert_ids: list[uuid.UUID]
    anomaly_ids: list[uuid.UUID]
    first_detected_at: datetime
    last_detected_at: datetime
    created_at: datetime
    updated_at: datetime


class RecommendationStatusIn(BaseModel):
    status: RecommendationStatus
    note: str | None = Field(default=None, max_length=2000)
    create_work_order: bool = Field(
        default=False, description="On accept: open a work order for the recommendation"
    )


class GenerateResult(BaseModel):
    created: int
    updated: int
    completed: int
    insights: int


# --- optimisation comparison -----------------------------------------------------------------


class Objectives(BaseModel):
    energy_kw: float | None
    health_stress: float | None
    energy_per_output: float | None
    downtime_risk: float | None


class OptimizationMachine(MachineRef):
    status: Literal["ok", "infeasible", "error"]
    detail: str | None
    demand_pct: float | None
    baseline_point: dict[str, Any] | None
    optimized_point: dict[str, Any] | None
    baseline: Objectives | None
    optimized: Objectives | None
    change_pct: dict[str, float | None]
    recommend_change: bool
    weighted_gain_pct: float | None
    risk_source: str | None
    measured_avg_power_kw: float | None = Field(description="Measured over the range")
    measured_coverage_pct: float | None


class OptimizationIn(BaseModel):
    site_id: uuid.UUID | None = None
    machine_ids: list[uuid.UUID] = Field(default_factory=list, max_length=12)
    weights: dict[str, float] = Field(
        default_factory=lambda: {"energy": 1.0, "health": 1.0, "efficiency": 1.0, "risk": 1.0}
    )
    start: datetime | None = None
    end: datetime | None = None


class OptimizationReport(BaseModel):
    simulated: Literal[True] = True
    physical_control: Literal["disabled"] = "disabled"
    note: str
    weights: dict[str, float]
    constraints: list[str]
    assumptions: list[str]
    machines: list[OptimizationMachine]
    simulated_totals: dict[str, float | None]
    measured_totals: dict[str, float | None]


# --- report and status -----------------------------------------------------------------------


class AnalyticsReport(BaseModel):
    generated_at: datetime
    scope: ScopeOut
    energy: EnergyReport
    operations: OperationsReport
    insights: InsightsReport
    recommendations: list[RecommendationOut] = Field(
        description="Open recommendations for the selected machines"
    )
    recommendations_total: int


class AnalyticsStatus(BaseModel):
    rollup_minutes: int
    data_through: datetime | None = Field(description="Rollups include readings up to here")
    last_run_at: datetime | None
    machines_with_data: int
