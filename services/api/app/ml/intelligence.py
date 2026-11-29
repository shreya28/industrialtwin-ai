"""Anomaly episodes, online drift streams and periodic drift checks (milestone 5).

Driven by ``PredictionService``: each cycle hands over, per machine, the minute frame it
already read, the M4 prediction and the M5 assessment. Nothing here queries readings on
its own, and nothing here changes a prediction.
"""

import logging
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from industrialtwin_ml.anomaly_train import PROFILE_COLUMNS, drift_inputs
from industrialtwin_ml.data import to_minutely
from industrialtwin_ml.drift import PSI_MAJOR, Adwin, feature_drift
from industrialtwin_ml.features import normalize
from industrialtwin_ml.predict import AnomalyResult, Prediction, Predictor
from sqlalchemy import select, update

from app.db.session import get_sessionmaker
from app.models import DriftEvent, MachineAnomaly
from app.telemetry.hub import Hub
from app.telemetry.registry import MachineInfo

logger = logging.getLogger(__name__)

SEVERITY_RANK = {"normal": 0, "warning": 1, "critical": 2}
STATUS_RANK = {"known_operating": 0, "known_fault": 1, "uncertain": 2, "unseen_pattern": 3}
EPISODE_TIMEOUT = timedelta(minutes=10)  # no assessment for this long closes an episode
FEATURE_DRIFT_WINDOW = timedelta(hours=6)
FEATURE_DRIFT_COOLDOWN = timedelta(hours=6)
STREAM_COOLDOWN = timedelta(hours=1)
FORECAST_CHECK_MIN = 15  # compare the 15-minute temperature forecast with what happened
RETRAIN = "retraining candidate recommended (industrialtwin-models candidate)"


@dataclass
class MachineCycle:
    """What one prediction cycle produced for one machine."""

    machine: MachineInfo
    readings: pd.DataFrame  # minute means (incl. sim_health when the simulator provides it)
    prediction: Prediction | None
    assessment: AnomalyResult | None


@dataclass
class _Streams:
    forecast_error: Adwin = field(default_factory=Adwin)
    anomaly_score: Adwin = field(default_factory=Adwin)
    concept_error: Adwin = field(default_factory=Adwin)
    pending_forecasts: deque[tuple[pd.Timestamp, float]] = field(default_factory=deque)


def assessment_view(a: AnomalyResult, machine: MachineInfo, at: datetime) -> dict[str, Any]:
    return {
        "machine_id": str(machine.asset_id),
        "machine_tag": machine.machine_id,
        "assessed_at": at.isoformat(),
        **a.to_dict(),
    }


class IntelligenceService:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.latest: dict[uuid.UUID, dict[str, Any]] = {}
        self._open: dict[uuid.UUID, uuid.UUID] = {}  # asset -> open episode id
        self._streams: dict[uuid.UUID, _Streams] = {}
        self._last_event: dict[tuple[str, str, str], datetime] = {}
        self._frames: dict[uuid.UUID, tuple[MachineInfo, pd.DataFrame]] = {}
        self.last_drift_check: datetime | None = None

    async def close_stale_episodes(self) -> None:
        """At startup: episodes left open by a previous process end at their last sighting."""
        async with get_sessionmaker()() as session:
            await session.execute(
                update(MachineAnomaly)
                .where(MachineAnomaly.ended_at.is_(None))
                .values(ended_at=MachineAnomaly.last_seen_at)
            )
            await session.commit()

    # --- per cycle ------------------------------------------------------------------------

    async def process(self, now: datetime, cycles: list[MachineCycle], model_version: str) -> None:
        events: list[DriftEvent] = []
        for c in cycles:
            self._frames[c.machine.asset_id] = (c.machine, c.readings)
            if c.assessment is not None:
                self.latest[c.machine.asset_id] = assessment_view(c.assessment, c.machine, now)
            await self._episode(now, c)
            events += self._streams_update(now, c, model_version)
        await self._close_timed_out(now)
        if events:
            await self._store(events)
        if self.latest:
            self.hub.publish({"type": "anomalies", "items": list(self.latest.values())})

    async def _episode(self, now: datetime, c: MachineCycle) -> None:
        a = c.assessment
        asset = c.machine.asset_id
        open_id = self._open.get(asset)
        unusual = a is not None and (a.severity != "normal" or a.alert)
        async with get_sessionmaker()() as session:
            if not unusual:
                if open_id is not None and a is not None:  # behaviour back to normal
                    ep = await session.get(MachineAnomaly, open_id)
                    if ep is not None:
                        ep.ended_at = ep.last_seen_at
                    del self._open[asset]
                    await session.commit()
                return
            assert a is not None
            ep = await session.get(MachineAnomaly, open_id) if open_id else None
            if ep is None:
                ep = MachineAnomaly(
                    id=uuid.uuid4(),
                    asset_id=asset,
                    started_at=now,
                    last_seen_at=now,
                    ended_at=None,
                    severity=a.severity,
                    status=a.status,
                    category=a.category,
                    alert=a.alert,
                    assessments=1,
                    model_version=a.model_version,
                    scores=a.scores,
                    contributions=a.contributions,
                    residuals=a.residuals,
                    reasons=a.reasons,
                    guard=a.guard,
                    novelty=a.novelty,
                )
                session.add(ep)
                self._open[asset] = ep.id
            else:
                ep.last_seen_at = now
                ep.assessments += 1
                ep.alert = ep.alert or a.alert
                worse = (SEVERITY_RANK[a.severity], STATUS_RANK[a.status]) > (
                    SEVERITY_RANK[ep.severity],
                    STATUS_RANK[ep.status],
                )
                if worse:  # keep the snapshot of the worst moment
                    ep.severity, ep.status, ep.category = a.severity, a.status, a.category
                    ep.scores, ep.contributions = a.scores, a.contributions
                    ep.residuals, ep.reasons = a.residuals, a.reasons
                    ep.guard, ep.novelty = a.guard, a.novelty
            await session.commit()

    async def _close_timed_out(self, now: datetime) -> None:
        if not self._open:
            return
        async with get_sessionmaker()() as session:
            for asset, ep_id in list(self._open.items()):
                ep = await session.get(MachineAnomaly, ep_id)
                if ep is None or now - ep.last_seen_at > EPISODE_TIMEOUT:
                    if ep is not None:
                        ep.ended_at = ep.last_seen_at
                    del self._open[asset]
            await session.commit()

    def _due(self, key: tuple[str, str, str], now: datetime, cooldown: timedelta) -> bool:
        last = self._last_event.get(key)
        if last is not None and now - last < cooldown:
            return False
        self._last_event[key] = now
        return True

    def _streams_update(self, now: datetime, c: MachineCycle, version: str) -> list[DriftEvent]:
        s = self._streams.setdefault(c.machine.asset_id, _Streams())
        events: list[DriftEvent] = []
        asset, tag = c.machine.asset_id, c.machine.machine_id

        def changed(adwin: Adwin, value: float) -> bool:
            # Only increases matter: errors / anomaly scores getting worse.
            return adwin.add(value) and bool(
                adwin.last_change
                and adwin.last_change["recent_mean"] > adwin.last_change["older_mean"]
            )

        def event(kind: str, feature: str, adwin: Adwin, note: str) -> None:
            if not self._due((str(asset), kind, feature), now, STREAM_COOLDOWN):
                return
            ch = adwin.last_change or {}
            older, recent = ch.get("older_mean", np.nan), ch.get("recent_mean", np.nan)
            events.append(
                DriftEvent(
                    id=uuid.uuid4(),
                    detected_at=now,
                    asset_id=asset,
                    kind=kind,
                    method="adwin",
                    feature=feature,
                    statistic=round(float(recent - older), 6),
                    p_value=None,
                    severity="major" if older > 0 and recent > 2 * older else "moderate",
                    recommendation=RETRAIN if kind != "sensor_behaviour" else None,
                    model_version=version,
                    details={"machine_tag": tag, **ch, "note": note},
                )
            )

        frame = c.readings
        # Prediction error: the 15-minute temperature forecast vs the minute that arrived.
        if c.prediction is not None:
            f15 = next(
                (f for f in c.prediction.temperature if f.horizon_min == FORECAST_CHECK_MIN), None
            )
            if f15 is not None and f15.value is not None:
                due = pd.Timestamp(c.prediction.window_end) + pd.Timedelta(
                    minutes=FORECAST_CHECK_MIN
                )
                s.pending_forecasts.append((due, float(f15.value)))
        while s.pending_forecasts and len(frame) and s.pending_forecasts[0][0] <= frame.index[-1]:
            due, predicted = s.pending_forecasts.popleft()
            actual = float(frame["temperature_c"].get(due, np.nan))
            if np.isfinite(actual):
                if changed(s.forecast_error, abs(predicted - actual)):
                    event(
                        "prediction_error",
                        "temperature_forecast_15min",
                        s.forecast_error,
                        "absolute error of the 15-minute temperature forecast (deg C) increased",
                    )
        # Sensor behaviour: the anomaly score's level shifted upwards.
        a = c.assessment
        if a is not None and "isolation_forest" in a.scores:
            if changed(s.anomaly_score, float(a.scores["isolation_forest"]["score"])):
                event(
                    "sensor_behaviour",
                    "isolation_forest_score",
                    s.anomaly_score,
                    "the machine's multivariate behaviour moved away from its usual pattern",
                )
        # Concept drift: needs labelled outcomes -> only where the simulator exposes health.
        if c.prediction is not None and "sim_health" in frame and len(frame):
            truth = frame["sim_health"].iloc[-1]
            if pd.notna(truth):
                err = abs(c.prediction.degradation - (1.0 - float(truth)))
                if changed(s.concept_error, err):
                    event(
                        "concept_drift",
                        "degradation_vs_ground_truth",
                        s.concept_error,
                        "simulation only: error of the degradation estimate against simulator "
                        "ground truth increased (real equipment has no such label)",
                    )
        return events

    # --- periodic feature / profile drift ---------------------------------------------------

    async def check_drift(self, now: datetime, predictor: Predictor) -> list[DriftEvent]:
        """PSI + KS of each machine's normal-looking minutes in the last 6 h against its own
        normal training operation (its machine type's for machines not in training). One
        event per machine and kind per check."""
        layer = predictor.bundle.get("anomaly")
        self.last_drift_check = now
        if not layer:
            return []
        drift = layer["drift"]
        events: list[DriftEvent] = []
        for asset, (machine, frame) in self._frames.items():
            recent = frame[frame.index >= pd.Timestamp(now - FEATURE_DRIFT_WINDOW)]
            if len(recent) < 60:
                continue
            refs = drift["machines"].get(machine.machine_id) or drift.get("types", {}).get(
                machine.machine_type, {}
            )
            if not refs:
                continue
            model = layer["models"].get(machine.machine_type)
            if model is None:
                continue
            normalized = normalize(to_minutely(recent), machine_limits(machine))
            # Compare like with like: references describe normal operation, so only minutes
            # the anomaly detectors judge normal are compared (wear and faults are anomalies,
            # not drift).
            inputs = model.inputs(normalized)
            scored = inputs.notna().any(axis=1)
            if not scored.any():
                continue
            _, _, code = model.severity(model.detector_scores(inputs[scored]))
            levels = drift_inputs(model, normalized).loc[inputs.index[scored][code == 0]]
            rows = feature_drift(refs, levels)
            for kind, cols in (
                ("operating_profile", set(PROFILE_COLUMNS)),
                ("feature_drift", set(levels.columns) - set(PROFILE_COLUMNS)),  # residuals
            ):
                drifted = [r for r in rows if r["drifted"] and r["feature"] in cols]
                if not drifted or not self._due(
                    (str(asset), kind, ""), now, FEATURE_DRIFT_COOLDOWN
                ):
                    continue
                top = max(drifted, key=lambda r: r["psi"])
                major = top["psi"] >= PSI_MAJOR
                events.append(
                    DriftEvent(
                        id=uuid.uuid4(),
                        detected_at=now,
                        asset_id=asset,
                        kind=kind,
                        method="psi+ks",
                        feature=top["feature"],
                        statistic=top["psi"],
                        p_value=top["ks_p_value"],
                        severity="major" if major else "moderate",
                        recommendation=RETRAIN if major and kind == "feature_drift" else None,
                        model_version=predictor.version,
                        details={
                            "machine_tag": machine.machine_id,
                            "reference": "machine"
                            if machine.machine_id in drift["machines"]
                            else "machine type",
                            "drifted": drifted,
                        },
                    )
                )
        if events:
            await self._store(events)
        return events

    async def _store(self, events: list[DriftEvent]) -> None:
        async with get_sessionmaker()() as session:
            session.add_all(events)
            await session.commit()
        self.hub.publish(
            {"type": "drift", "items": [{"kind": e.kind, "feature": e.feature} for e in events]}
        )

    async def open_episode_ids(self) -> list[uuid.UUID]:
        async with get_sessionmaker()() as session:
            rows = await session.scalars(
                select(MachineAnomaly.id).where(MachineAnomaly.ended_at.is_(None))
            )
            return list(rows)


def machine_limits(machine: MachineInfo) -> dict[str, dict[str, float | None]]:
    """Operating limits in the shape the ML package expects."""
    return {
        metric: {
            "warn_low": lim.warn_low,
            "alarm_low": lim.alarm_low,
            "warn_high": lim.warn_high,
            "alarm_high": lim.alarm_high,
        }
        for metric, lim in machine.limits.items()
    }
