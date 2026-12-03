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
from industrialtwin_ml.minutes import MINUTE_COLUMNS
from industrialtwin_ml.predict import BundleError, Prediction, Predictor, find_bundle
from industrialtwin_ml.train import metrics_view
from sqlalchemy import text

from app.core.observability import ML_INFERENCE
from app.core.workers import beat
from app.db.session import get_sessionmaker
from app.ml.intelligence import IntelligenceService, MachineCycle, machine_limits
from app.ml.views import to_out
from app.models import MachinePrediction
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


class PredictionService:
    def __init__(
        self,
        registry: MachineRegistry,
        hub: Hub,
        *,
        model_dir: str,
        window_min: int = 120,
        drift_interval_s: float = 900.0,
    ) -> None:
        self.registry = registry
        self.hub = hub
        self.model_dir = Path(model_dir)
        self.window = timedelta(minutes=window_min)
        self.predictor: Predictor | None = None
        self._loaded_path: Path | None = None
        self._last_error: str | None = None
        self.last_run_at: datetime | None = None
        self.drift_interval = timedelta(seconds=drift_interval_s)
        #: Milestone 5: anomaly episodes and drift, fed by the same cycle.
        self.intelligence = IntelligenceService(hub)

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
        """Training metadata and evaluation metrics of the loaded bundle (no fitted models;
        for milestone-5 bundles this includes the anomaly layer's evaluation)."""
        view = metrics_view(self.ensure_model().bundle)
        view.pop("feature_columns", None)
        for task in view["tasks"].values():
            task.pop("columns", None)
        return view

    # --- prediction -----------------------------------------------------------------------

    async def _recent(self, asset_id: uuid.UUID, now: datetime, window: timedelta) -> pd.DataFrame:
        """The window's complete minutes, from ``minute_aggregates`` (migration 0005): the
        same function the training loader uses, so live inputs match training inputs. Per
        metric: the last reading (model input) plus within-minute mean/min/max/std/rate of
        change (high-frequency path). Raw readings stay in ``machine_readings``."""
        async with get_sessionmaker()() as session:
            result = await session.execute(
                text("SELECT * FROM minute_aggregates(:asset, :since, :until)"),
                {"asset": asset_id, "since": now - window, "until": now},
            )
            rows = result.mappings().all()
        frame = pd.DataFrame([dict(r) for r in rows], columns=["minute", *MINUTE_COLUMNS])
        if frame.empty:
            return frame.set_index("minute")
        frame["minute"] = pd.to_datetime(frame["minute"], utc=True)
        frame = frame.set_index("minute")
        numeric = [c for c in MINUTE_COLUMNS if c != "sim_scenario"]
        frame[numeric] = frame[numeric].astype(float)
        return frame

    async def infer_machine(self, machine: MachineInfo, now: datetime) -> MachineCycle | None:
        """One read of recent minute means -> M4 prediction and M5 assessment."""
        predictor = self.ensure_model()
        # At least the history the model's longest features were trained on (+ margin).
        window = max(self.window, timedelta(minutes=predictor.history_min + 30))
        readings = await self._recent(machine.asset_id, now, window)
        if readings.empty:
            return None
        # Stale data must not produce a "current" prediction.
        if now - readings.index[-1].to_pydatetime() > timedelta(minutes=10):
            return None
        limits = machine_limits(machine)

        def infer() -> MachineCycle:
            # Model inputs never include ground truth: the predictor ignores sim_health.
            # Ground truth never reaches a model (predictors ignore it too).
            inputs = readings.drop(columns=["sim_health", "sim_scenario"])
            with ML_INFERENCE.time():
                return MachineCycle(
                    machine=machine,
                    readings=readings,
                    prediction=predictor.predict(inputs, limits, machine.machine_type),
                    assessment=predictor.assess(inputs, limits, machine.machine_type),
                )

        return await asyncio.to_thread(infer)

    async def predict_machine(self, machine: MachineInfo, now: datetime) -> Prediction | None:
        cycle = await self.infer_machine(machine, now)
        return cycle.prediction if cycle else None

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
        cycles: list[MachineCycle] = []
        for machine in machines:
            try:
                cycle = await self.infer_machine(machine, now)
            except Exception:
                logger.exception("Prediction failed for %s", machine.machine_id)
                continue
            if cycle is None:
                continue
            cycles.append(cycle)
            result = cycle.prediction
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
        predictor = self.ensure_model()
        try:
            await self.intelligence.process(now, cycles, predictor.version)
            last = self.intelligence.last_drift_check
            if last is None or now - last >= self.drift_interval:
                await self.intelligence.check_drift(now, predictor)
        except Exception:  # monitoring must never stop predictions
            logger.exception("Anomaly / drift processing failed")
        self.last_run_at = now
        return stored

    def _tag(self, asset_id: uuid.UUID) -> str | None:
        machine = self.registry.get(asset_id)
        return machine.machine_id if machine else None

    async def run_forever(self, interval_s: float) -> None:
        while True:
            try:
                made = await self.run()
                beat("predictions")
                logger.debug("Stored %d predictions", len(made))
            except PredictionsUnavailableError as exc:
                logger.debug("Predictions unavailable: %s", exc)
            except Exception:
                logger.exception("Prediction cycle failed")
            await asyncio.sleep(interval_s)
