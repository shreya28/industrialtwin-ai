"""Milestone 8: the fleet overview across sites."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DataSource = Literal["simulated", "real", "mixed", "none"]


class SiteHealth(BaseModel):
    mean_health_pct: float | None = Field(
        description="Mean of 100 x (1 - degradation) over machines with a recent prediction"
    )
    min_health_pct: float | None
    machines_with_prediction: int


class SiteRisk(BaseModel):
    max_failure_risk: float | None = Field(
        description="Highest latest failure-risk score (0..1, a ranking, not a probability)"
    )
    machines_high_risk: int = Field(description="Machines whose latest risk level is high")
    riskiest_machine: str | None


class SiteEnergy(BaseModel):
    energy_kwh: float | None = Field(
        description="Sum over minutes with data of the minute's average power / 60"
    )
    utilization_pct: float | None = Field(
        description="Mean reported utilization over minutes with data"
    )
    coverage_pct: float | None = Field(
        description="Share of machine-minutes in the range that had telemetry"
    )
    machines_reporting: int


class SiteComparison(BaseModel):
    site_id: uuid.UUID
    code: str
    name: str
    archived: bool
    machines: int
    machines_by_state: dict[str, int]
    health: SiteHealth
    risk: SiteRisk
    energy: SiteEnergy
    active_alerts: dict[str, int]
    active_alerts_total: int
    open_incidents: int
    pending_work_orders: int
    overdue_work_orders: int
    alerts_raised: int = Field(description="Alerts first seen in the date range")
    incidents_opened: int = Field(description="Incidents opened in the date range")
    work_orders_completed: int = Field(description="Work orders completed in the date range")
    data_source: DataSource = Field(
        description="Whether the latest readings came from the simulator"
    )


class FleetTotals(BaseModel):
    sites: int
    machines: int
    machines_by_state: dict[str, int]
    active_alerts: int
    critical_alerts: int
    open_incidents: int
    pending_work_orders: int
    overdue_work_orders: int
    energy_kwh: float | None


class UnavailableMetric(BaseModel):
    metric: str
    reason: str


class FleetOverview(BaseModel):
    generated_at: datetime
    start: datetime
    end: datetime
    totals: FleetTotals
    sites: list[SiteComparison]
    risk_ranking: list[uuid.UUID] = Field(
        description="Sites ordered by highest failure risk first (sites without predictions last)"
    )
    unavailable: list[UnavailableMetric]
    notes: list[str]
