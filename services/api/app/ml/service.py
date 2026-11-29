"""Prediction service: recent readings from PostgreSQL -> trained models -> stored predictions.

* The bundle is loaded from ``MODEL_DIR`` (``LATEST`` names the version) and reloaded
  automatically when a newer one is trained.
* Model inference is CPU-bound, so it runs in a worker thread and never blocks the event
  loop that serves HTTP, WebSockets and MQTT ingestion.
* Predictions are stored (history) and broadcast to WebSocket clients.
"""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from industrialtwin_ml.config import METRICS
from industrialtwin_ml.data import Limits
from industrialtwin_ml.predict import BundleError, Prediction, Predictor, find_bundle
from sqlalchemy import Interval, func, literal, literal_column, select

from app.db.session import get_sessionmaker
from app.ml.views import to_out
from app.models import MachinePrediction, MachineReading
from app.telemetry.hub import Hub
from app.telemetry.registry import MachineInfo, MachineRegistry

logger = logging.getLogger(__name__)


class PredictionsUnavailableError(RuntimeError):
    """No usable trained model (not trained yet, or incompatible)."""


@dataclass
class ModelStatus:
    available: bool
    version: str | None
    path: str | None
    detail: str | None


def _limits(machine: MachineInfo) -> Limits:
    return {
        metric: {
            "warn_low": lim.warn_low,
            "alarm_low": lim.alarm_low,
            "warn_high": lim.warn_high,
            "alarm_high": lim.alarm_high,
        }
        for metric, lim in machine.limits.items()
    }


class PredictionService:
    def __init__(
        self,
        registry: MachineRegistry,
        hub: Hub,
        *,
        model_dir: str,
        window_min: int = 120,
    ) -> None:
        self.registry = registry
        self.hub = hub
        self.model_dir = Path(model_dir)
        self.window = timedelta(minutes=window_min)
        self.predictor: Predictor | None = None
        self._loaded_path: Path | None = None
        self._last_error: str | None = None
        self.last_run_at: datetime | None = None

    # --- model ----------------------------------------------------------------------------

    def ensure_model(self) -> Predictor:
        """Load the latest bundle if it changed; raise if none is usable."""
        try:
            path = find_bundle(self.model_dir)
        except BundleError as exc:
            self.predictor, self._loaded_path, self._last_error = None, None, str(exc)
            raise PredictionsUnavailableError(str(exc)) from exc
        if self.predictor is None or path != self._loaded_path:
            try:
                self.predictor = Predictor.load(path)
            except Exception as exc:  # corrupt/incompatible bundle must not crash the API
                self.predictor, self._loaded_path = None, None
                self._last_error = f"could not load {path}: {exc}"
                raise PredictionsUnavailableError(self._last_error) from exc
            self._loaded_path = path
            self._last_error = None
            logger.info("Loaded prediction model %s", self.predictor.version)
        return self.predictor

    def status(self) -> ModelStatus:
        try:
            predictor = self.ensure_model()
        except PredictionsUnavailableError as exc:
            return ModelStatus(False, None, None, str(exc))
        return ModelStatus(True, predictor.version, str(self._loaded_path), None)

    def bundle_metadata(self) -> dict[str, Any]:
        """Training metadata and evaluation metrics of the loaded bundle (no fitted models)."""
        bundle = self.ensure_model().bundle
        return {
            k: v
            for k, v in bundle.items()
            if k not in ("tasks", "feature_ranges", "feature_columns")
        } | {
            "tasks": {
                name: {k: v for k, v in task.items() if k not in ("model", "columns")}
                for name, task in bundle["tasks"].items()
            }
        }

    # --- prediction -----------------------------------------------------------------------

    async def _recent(self, asset_id: uuid.UUID, now: datetime, window: timedelta) -> pd.DataFrame:
        """Per-minute means of the window, averaged in SQL. The model works on minute means
        anyway, and live machines report at 1 Hz: this reads ~60x fewer rows."""
        minute = func.date_bin(
            literal(timedelta(minutes=1), Interval()),
            MachineReading.time,
            literal_column("TIMESTAMPTZ '2000-01-01'"),
        ).label("minute")
        averages = [func.avg(getattr(MachineReading, m)).label(m) for m in METRICS]
        async with get_sessionmaker()() as session:
            rows = (
                await session.execute(
                    select(minute, *averages)
                    .where(
                        MachineReading.asset_id == asset_id,
                        MachineReading.time >= now - window,
                    )
                    .group_by(minute)
                    .order_by(minute)
                )
            ).all()
        frame = pd.DataFrame(rows, columns=["time", *METRICS])
        if frame.empty:
            return frame
        frame["time"] = pd.to_datetime(frame["time"], utc=True)
        return frame.set_index("time").astype(float)

    async def predict_machine(self, machine: MachineInfo, now: datetime) -> Prediction | None:
        predictor = self.ensure_model()
        # At least the history the model's longest features were trained on (+ margin).
        window = max(self.window, timedelta(minutes=predictor.history_min + 30))
        readings = await self._recent(machine.asset_id, now, window)
        if readings.empty:
            return None
        # Stale data must not produce a "current" prediction.
        if now - readings.index[-1].to_pydatetime() > timedelta(minutes=10):
            return None
        return await asyncio.to_thread(
            predictor.predict, readings, _limits(machine), machine.machine_type
        )

    async def run(self, asset_ids: list[uuid.UUID] | None = None) -> list[MachinePrediction]:
        """Predict for the given machines (default: all registered) and store the results."""
        self.ensure_model()
        if not len(self.registry):
            await self.registry.refresh()
        machines = [
            m for m in self.registry.all() if asset_ids is None or m.asset_id in set(asset_ids)
        ]
        now = datetime.now(UTC)
        stored: list[MachinePrediction] = []
        for machine in machines:
            try:
                result = await self.predict_machine(machine, now)
            except Exception:
                logger.exception("Prediction failed for %s", machine.machine_id)
                continue
            if result is None:
                continue
            stored.append(
                MachinePrediction(
                    id=uuid.uuid4(),
                    asset_id=machine.asset_id,
                    created_at=now,
                    window_end=datetime.fromisoformat(result.window_end),
                    model_version=result.model_version,
                    degradation=result.degradation,
                    failure_risk=result.failure_risk,
                    failure_risk_level=result.failure_risk_level,
                    rul_hours=result.rul_hours,
                    confidence=result.confidence,
                    data_completeness=result.data_completeness,
                    temperature_forecast=[f.__dict__ for f in result.temperature],
                    vibration_forecast=[f.__dict__ for f in result.vibration],
                )
            )
        if stored:
            async with get_sessionmaker()() as session:
                session.add_all(stored)
                await session.commit()
            self.hub.publish(
                {
                    "type": "predictions",
                    "items": [
                        to_out(p, self._tag(p.asset_id)).model_dump(mode="json") for p in stored
                    ],
                }
            )
        self.last_run_at = now
        return stored

    def _tag(self, asset_id: uuid.UUID) -> str | None:
        machine = self.registry.get(asset_id)
        return machine.machine_id if machine else None

    async def run_forever(self, interval_s: float) -> None:
        while True:
            try:
                made = await self.run()
                logger.debug("Stored %d predictions", len(made))
            except PredictionsUnavailableError as exc:
                logger.debug("Predictions unavailable: %s", exc)
            except Exception:
                logger.exception("Prediction cycle failed")
            await asyncio.sleep(interval_s)
