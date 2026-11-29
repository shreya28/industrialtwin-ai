"""Stored prediction -> API/WebSocket representation (one shape for REST and live events)."""

from datetime import datetime, timedelta
from typing import Any

from industrialtwin_ml.config import RUL_CAP_H

from app.models import MachinePrediction
from app.schemas.prediction import ForecastPoint, PredictionOut


def _forecast(points: list[dict[str, Any]], window_end: datetime) -> list[ForecastPoint]:
    return [
        ForecastPoint(
            horizon_min=int(p["horizon_min"]),
            at=window_end + timedelta(minutes=int(p["horizon_min"])),
            value=p["value"],
            low=p["low"],
            high=p["high"],
        )
        for p in points
    ]


def to_out(p: MachinePrediction, tag: str | None) -> PredictionOut:
    return PredictionOut(
        id=p.id,
        machine_id=p.asset_id,
        machine_tag=tag,
        created_at=p.created_at,
        window_end=p.window_end,
        model_version=p.model_version,
        degradation=p.degradation,
        failure_risk=p.failure_risk,
        failure_risk_level=p.failure_risk_level,
        rul_hours=p.rul_hours,
        rul_capped=p.rul_hours is not None and p.rul_hours >= RUL_CAP_H - 0.05,
        confidence=p.confidence,
        data_completeness=p.data_completeness,
        temperature_forecast=_forecast(p.temperature_forecast, p.window_end),
        vibration_forecast=_forecast(p.vibration_forecast, p.window_end),
    )
