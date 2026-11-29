import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

RiskLevel = Literal["low", "elevated", "high"]
Confidence = Literal["high", "medium", "low"]


class ForecastPoint(BaseModel):
    horizon_min: int
    at: datetime = Field(description="window_end + horizon")
    value: float
    low: float = Field(description="~10th percentile (from validation residuals)")
    high: float = Field(description="~90th percentile (from validation residuals)")


class PredictionOut(BaseModel):
    id: uuid.UUID
    machine_id: uuid.UUID
    machine_tag: str | None
    created_at: datetime
    window_end: datetime = Field(description="Last minute of data the prediction used")
    model_version: str
    degradation: float = Field(description="Estimated wear 0 (new) .. 1; failure at ~0.65")
    failure_risk: float = Field(
        description="Risk score 0..1 for failure within the risk horizon (higher = more likely). "
        "A ranking score from class-weighted models, not a calibrated probability."
    )
    failure_risk_level: RiskLevel
    rul_hours: float | None = Field(
        description="Remaining useful life in hours; only estimated when failure risk is "
        "elevated or high (null otherwise)"
    )
    rul_capped: bool = Field(description="RUL is at the model's upper limit (>= cap)")
    confidence: Confidence
    data_completeness: float
    temperature_forecast: list[ForecastPoint]
    vibration_forecast: list[ForecastPoint]


class HealthAssessment(BaseModel):
    machine_id: uuid.UUID
    machine_tag: str
    health_score: float = Field(description="100 x (1 - degradation)")
    status: Literal["healthy", "watch", "maintenance_soon", "maintenance_now"]
    summary: str
    prediction: PredictionOut
    stale: bool = Field(description="Prediction is older than three prediction intervals")


class FailureRisk(BaseModel):
    machine_id: uuid.UUID
    machine_tag: str
    score: float = Field(description="Risk score 0..1; not a calibrated probability")
    level: RiskLevel
    horizon_hours: int
    decision_threshold: float | None = Field(
        description="Score at or above which the model flags a failure (chosen by grouped "
        "cross-validation, maximising TPR - FPR)"
    )
    early_warning_threshold: float | None = Field(
        description="Score at or above which risk is 'elevated' (flagged at most 20% of "
        "non-failing periods in cross-validation)"
    )
    rul_hours: float | None
    rul_capped: bool
    created_at: datetime
    model_version: str
    stale: bool


class RunPredictionsRequest(BaseModel):
    machine_ids: list[uuid.UUID] | None = Field(
        default=None, max_length=500, description="Default: every machine"
    )


class RunPredictionsResult(BaseModel):
    model_version: str
    predicted: int
    items: list[PredictionOut]


class ModelInfo(BaseModel):
    available: bool
    version: str | None
    detail: str | None = None
    evaluation_note: str = Field(
        description="What the metrics mean (synthetic simulator data, not field validation)"
    )
    metadata: dict[str, Any] | None = Field(
        default=None,
        description="Training config, dataset summary, library versions and per-task "
        "validation/test metrics for every candidate model and baseline",
    )
