import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["normal", "warning", "critical"]
Status = Literal["known_operating", "known_fault", "unseen_pattern", "uncertain"]

CONTRIBUTION_NOTE = (
    "Sensor contributions are SHAP values of the Isolation Forest: how much each sensor's "
    "readings pushed this minute towards 'unusual'. They show association with the anomaly "
    "score, not what caused the fault."
)


class Contribution(BaseModel):
    sensor: str
    share: float


class AnomalyAssessmentOut(BaseModel):
    """Latest assessment of one machine (refreshed every prediction cycle)."""

    machine_id: uuid.UUID
    machine_tag: str
    assessed_at: datetime
    model_version: str
    window_end: datetime
    severity: Severity
    status: Status
    category: str
    alert: bool = Field(
        description="Investigation alert: unseen pattern or predictions outside training data"
    )
    reasons: list[str]
    votes: dict[str, int]
    scores: dict[str, dict[str, float]]
    contributions: list[Contribution]
    residuals: dict[str, float] = Field(
        description="Standardised deviation of each sensor from normal at the current load"
    )
    guard: dict[str, Any] | None
    novelty: dict[str, Any] | None
    data_completeness: float
    fast_path: dict[str, Any] | None = Field(
        default=None,
        description="High-frequency path: within-minute ranges vs the machine's own baseline "
        "(inactive without high-frequency data)",
    )


class AnomalyEpisodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    machine_id: uuid.UUID = Field(validation_alias="asset_id")
    machine_tag: str | None = None
    started_at: datetime
    last_seen_at: datetime
    ended_at: datetime | None
    severity: Severity
    status: Status
    category: str
    alert: bool
    assessments: int
    model_version: str
    scores: dict[str, Any]
    contributions: list[Contribution]
    residuals: dict[str, Any]
    reasons: list[str]
    guard: dict[str, Any] | None
    novelty: dict[str, Any] | None


class DriftEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    detected_at: datetime
    machine_id: uuid.UUID | None = Field(validation_alias="asset_id")
    machine_tag: str | None = None
    kind: str
    method: str
    feature: str | None
    statistic: float
    p_value: float | None
    severity: str
    recommendation: str | None
    model_version: str
    details: dict[str, Any]


class TimelineBucket(BaseModel):
    start: datetime
    warning: int
    critical: int
    alerts: int


class AnomalySummary(BaseModel):
    hours: int
    total: int = Field(description="Anomaly episodes that started in the window")
    critical: int
    warning: int
    alerts: int = Field(description="Episodes with an investigation alert")
    unseen_patterns: int
    out_of_distribution: int = Field(
        description="Episodes where the operating data was outside the prediction models' "
        "training distribution"
    )
    unusual_machines: list[str] = Field(description="Machines with an open episode")
    drift_events: int
    by_category: dict[str, int]
    by_status: dict[str, int]
    timeline: list[TimelineBucket]
    contribution_note: str = CONTRIBUTION_NOTE
    layer_available: bool = Field(description="The served model has an anomaly layer")


class GateOut(BaseModel):
    name: str
    passed: bool
    detail: str


class ModelVersionOut(BaseModel):
    version: str
    status: str
    parent: str | None = None
    registered_at: str | None = None
    promoted_at: str | None = None
    created_at: str | None = None
    note: str | None = None
    data_range: list[str] | None = None
    readings: int | None = None
    has_anomaly_layer: bool | None = None
    summary: dict[str, Any] = {}
    gates: dict[str, Any] | None = None


class RegistryOut(BaseModel):
    champion: str | None
    served: str | None = Field(description="Version the API has loaded")
    versions: list[ModelVersionOut]
    history: list[dict[str, Any]]
    rules: list[str]


class RegistryAction(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class MachineAnomaliesOut(BaseModel):
    latest: AnomalyAssessmentOut | None
    episodes: list[AnomalyEpisodeOut]
