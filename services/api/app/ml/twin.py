"""Digital-twin services for the simulation lab (milestone 6).

The twin is the simulator's physics model with each machine's nameplate data (``FLEET_FILE``,
the simulator's ``fleet.json``). This module resolves a registered machine to its nameplate
spec, works out its current operating point and health from stored data, and runs the
CPU-bound simulations in a worker thread so the event loop keeps serving telemetry.

**Physical control is disabled.** Nothing here publishes MQTT commands or writes to a
machine; results are simulations, and every response says so.
"""

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Literal

from industrialtwin_common.fleet import Fleet, MachineSpec, load_fleet
from industrialtwin_ml.predict import Predictor
from industrialtwin_ml.twin.control import NumpyPolicy
from industrialtwin_ml.twin.whatif import SPEED_RANGE, OperatingPoint
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ml.service import PredictionService, PredictionsUnavailableError
from app.models import Asset, MachinePrediction, MachineReading

logger = logging.getLogger(__name__)

PHYSICAL_CONTROL = "disabled"
SIMULATED_NOTE = (
    "Simulated on the digital twin (the simulator's physics model with this machine's "
    "nameplate data). Not a measurement. Physical machine control is disabled: nothing is "
    "sent to any machine."
)
RL_DIR = "rl"


class TwinUnavailableError(RuntimeError):
    """No nameplate data (FLEET_FILE unset or unreadable) or the machine is not in it."""


@dataclass(frozen=True)
class MachineContext:
    asset: Asset
    spec: MachineSpec
    current: OperatingPoint
    current_source: Literal["latest reading", "nameplate"]
    reading_at: datetime | None
    health: float
    health_source: Literal["latest prediction", "nameplate"]
    prediction_at: datetime | None


class TwinService:
    def __init__(self, fleet_file: str | None, predictions: PredictionService) -> None:
        self.fleet_file = fleet_file
        self.predictions = predictions

    @property
    def model_dir(self) -> Path:
        """Same directory as the prediction models (RL policies live in ``rl/``)."""
        return self.predictions.model_dir

    def predictor(self) -> Predictor | None:
        """The loaded failure-risk model, or None (the twin then uses alarm proximity)."""
        try:
            return self.predictions.ensure_model()
        except PredictionsUnavailableError:
            return None

    @cached_property
    def fleet(self) -> Fleet:
        if not self.fleet_file:
            raise TwinUnavailableError("FLEET_FILE is not set: no nameplate data for the twin")
        try:
            return load_fleet(Path(self.fleet_file))
        except (OSError, ValueError) as exc:
            raise TwinUnavailableError(f"cannot read FLEET_FILE: {exc}") from exc

    def spec(self, tag: str) -> MachineSpec:
        for spec in self.fleet.machines:
            if spec.machine_id == tag:
                return spec
        raise TwinUnavailableError(f"{tag} has no nameplate data in the fleet file")

    async def context(self, session: AsyncSession, asset: Asset) -> MachineContext:
        """Current operating point (latest reading, else the nameplate profile) and health
        (1 - the latest predicted degradation, else the nameplate value)."""
        spec = self.spec(asset.tag)
        reading = await session.scalar(
            select(MachineReading)
            .where(MachineReading.asset_id == asset.id)
            .order_by(MachineReading.time.desc())
            .limit(1)
        )
        if reading is not None and reading.utilization_pct is not None:
            load = min(100.0, max(20.0, float(reading.utilization_pct)))
            current, source, at = OperatingPoint(round(load, 1)), "latest reading", reading.time
        else:
            current, source, at = OperatingPoint(spec.utilization_target), "nameplate", None
        prediction = await session.scalar(
            select(MachinePrediction)
            .where(MachinePrediction.asset_id == asset.id)
            .order_by(MachinePrediction.created_at.desc())
            .limit(1)
        )
        if prediction is not None:
            health = min(1.0, max(0.1, 1.0 - prediction.degradation))
            health_source, predicted_at = "latest prediction", prediction.created_at
        else:
            health, health_source, predicted_at = spec.initial_health, "nameplate", None
        return MachineContext(
            asset=asset,
            spec=spec,
            current=current,
            current_source=source,  # type: ignore[arg-type]
            reading_at=at,
            health=round(health, 4),
            health_source=health_source,  # type: ignore[arg-type]
            prediction_at=predicted_at,
        )

    # --- reinforcement learning ------------------------------------------------------------

    def rl_report(self, tag: str) -> dict[str, Any] | None:
        path = self.model_dir / RL_DIR / tag / "report.json"
        if not path.is_file():
            return None
        try:
            report: dict[str, Any] = json.loads(path.read_text())
        except (OSError, ValueError):
            logger.warning("Unreadable RL report %s", path)
            return None
        return report

    def rl_policy(self, tag: str) -> NumpyPolicy | None:
        path = self.model_dir / RL_DIR / tag / "policy.npz"
        if not path.is_file():
            return None
        try:
            return NumpyPolicy.load(path)
        except (OSError, ValueError, KeyError):
            logger.warning("Unreadable RL policy %s", path)
            return None


def speed_curve_pct(load_pct: float) -> float:
    """The VFD's load-following speed (% of rated) used when no speed is set."""
    return round(100 * (SPEED_RANGE[0] + (1 - SPEED_RANGE[0]) * load_pct / 100), 2)


async def run_in_thread[T](fn: Any, *args: Any, **kwargs: Any) -> T:
    result: T = await asyncio.to_thread(fn, *args, **kwargs)
    return result


def model_version(predictor: Predictor | None) -> str | None:
    return predictor.version if predictor is not None else None


__all__ = [
    "PHYSICAL_CONTROL",
    "SIMULATED_NOTE",
    "MachineContext",
    "TwinService",
    "TwinUnavailableError",
    "model_version",
    "run_in_thread",
    "speed_curve_pct",
]
