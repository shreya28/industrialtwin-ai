"""Inference: recent readings of one machine -> predictions from a trained bundle."""

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from industrialtwin_ml.config import FORECAST_HORIZONS_MIN, METRICS, MIN_HISTORY_MIN, RUL_CAP_H
from industrialtwin_ml.data import Limits, split_lives, to_minutely
from industrialtwin_ml.features import (
    FEATURE_COLUMNS,
    build_features,
    denormalize,
    normalize,
    validate_features,
)
from industrialtwin_ml.highfreq import transient_check
from industrialtwin_ml.minutes import AGGREGATION_SCHEMA
from industrialtwin_ml.models import positive_proba
from industrialtwin_ml.novelty import classify
from industrialtwin_ml.train import BUNDLE_FILE, SUPPORTED_SCHEMAS

# RUL is only reported when the models see degradation; otherwise it is not meaningful.


SEVERITY_RANK = {"normal": 0, "warning": 1, "critical": 2}


class BundleError(RuntimeError):
    pass


@dataclass
class AnomalyResult:
    """Anomaly / novelty assessment of one machine's latest minute. Never alters the
    M4 predictions: it describes how trustworthy they are and what looks unusual."""

    model_version: str
    window_end: str
    severity: str  # normal | warning | critical
    status: str  # known_operating | known_fault | unseen_pattern | uncertain
    category: str  # none | vibration | thermal | pressure | power | mechanical_electrical | ...
    alert: bool  # investigation alert (unseen pattern or predictions outside training data)
    reasons: list[str]
    votes: dict[str, int]
    scores: dict[str, dict[str, float]]
    contributions: list[dict[str, Any]]  # SHAP shares per sensor (association, not cause)
    residuals: dict[str, float]  # standardised deviation from normal at this load
    guard: dict[str, Any] | None
    novelty: dict[str, Any] | None
    data_completeness: float
    # High-frequency path (within-minute ranges; see highfreq.py). None when the readings
    # carry no minute aggregates.
    fast_path: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Forecast:
    horizon_min: int
    value: float | None
    low: float | None  # 10th / 90th percentile band from validation residuals
    high: float | None


@dataclass
class Prediction:
    model_version: str
    window_end: str  # last minute of data used
    temperature: list[Forecast]
    vibration: list[Forecast]
    degradation: float  # 0 (as new) .. 1 (failed); model estimate of 1 - health
    failure_risk: float  # probability of failure within the risk horizon
    failure_risk_level: str  # low | elevated | high
    rul_hours: float | None  # None when no degradation trend is detected
    rul_capped: bool  # True when the estimate is at the training cap
    confidence: str  # high | medium | low
    data_completeness: float  # share of the last hour with sensor values
    out_of_range_features: float  # share of features outside the training 1-99 % range

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def find_bundle(model_dir: Path) -> Path:
    latest = model_dir / "LATEST"
    if not latest.exists():
        raise BundleError(f"no trained model in {model_dir} (LATEST missing)")
    path = model_dir / latest.read_text().strip() / BUNDLE_FILE
    if not path.exists():
        raise BundleError(f"bundle file not found: {path}")
    return path


class Predictor:
    def __init__(self, bundle: dict[str, Any]) -> None:
        if bundle.get("schema") not in SUPPORTED_SCHEMAS:
            raise BundleError(f"unsupported bundle schema {bundle.get('schema')}")
        if bundle.get("feature_columns") != FEATURE_COLUMNS:
            raise BundleError("bundle was trained with different features; retrain it")
        missing = {
            "forecast_temperature",
            "forecast_vibration",
            "degradation",
            "failure_risk",
        } - set(bundle["tasks"])
        if missing:
            raise BundleError(f"bundle lacks tasks: {sorted(missing)}")
        if not bundle["tasks"]["failure_risk"].get("early_warning"):
            raise BundleError("bundle lacks the failure-risk early-warning threshold; retrain it")
        spec = bundle["config"].get("input")
        if spec is not None and spec.get("aggregation_schema") != AGGREGATION_SCHEMA:
            raise BundleError(
                f"bundle expects minute aggregation schema {spec.get('aggregation_schema')}, "
                f"this code produces {AGGREGATION_SCHEMA}; retrain it"
            )
        # Bundles without the key (M4/M5) were trained on one reading per minute, the same
        # input definition; see the compatibility evaluation in ml/README.md.
        self.bundle = bundle
        self.version: str = bundle["version"]
        self._ranges: dict[str, tuple[float, float]] = bundle.get("feature_ranges", {})
        #: Minutes of raw history to pass to ``predict`` so features match training.
        self.history_min: int = int(bundle["config"]["history_min"])
        #: M4 bundles (schema 3) have no anomaly layer; ``assess`` then returns None.
        self.has_anomaly_layer: bool = "anomaly" in bundle

    @classmethod
    def load(cls, path: Path) -> "Predictor":
        return cls(joblib.load(path))

    def _task(self, name: str) -> dict[str, Any]:
        task: dict[str, Any] = self.bundle["tasks"][name]
        return task

    def _regress(self, name: str, X: pd.DataFrame) -> np.ndarray:
        task = self._task(name)
        return np.asarray(task["model"].predict(X[task["columns"]]), dtype=float)

    def assess(
        self, readings: pd.DataFrame, limits: Limits, machine_type: str
    ) -> "AnomalyResult | None":
        """Anomaly / novelty assessment (same input as ``predict``); None without a layer."""
        return assess(self, readings, limits, machine_type)

    def predict(
        self, readings: pd.DataFrame, limits: Limits, machine_type: str
    ) -> Prediction | None:
        """``readings``: recent raw rows (DatetimeIndex, metric columns). Returns None when
        the current life has less than MIN_HISTORY_MIN minutes of data."""
        lives = split_lives(readings)
        if not lives:
            return None
        minutely = to_minutely(lives[-1])
        if len(minutely) < MIN_HISTORY_MIN:
            return None
        feats = build_features(normalize(minutely, limits), machine_type)
        X = validate_features(feats.iloc[[-1]])

        forecasts: dict[str, list[Forecast]] = {}
        for task, metric in (
            ("forecast_temperature", "temperature_c"),
            ("forecast_vibration", "vibration_mm_s"),
        ):
            rows = pd.concat([X.assign(horizon_min=float(h)) for h in FORECAST_HORIZONS_MIN])
            ratios = self._regress(task, rows)
            lo_q, hi_q = self._task(task)["interval"] or (0.0, 0.0)
            forecasts[task] = [
                Forecast(
                    horizon_min=h,
                    value=_round(denormalize(metric, float(r), limits)),
                    low=_round(denormalize(metric, float(r + lo_q), limits)),
                    high=_round(denormalize(metric, float(r + hi_q), limits)),
                )
                for h, r in zip(FORECAST_HORIZONS_MIN, ratios, strict=True)
            ]

        degradation = float(np.clip(self._regress("degradation", X)[0], 0.0, 1.0))
        risk_task = self._task("failure_risk")
        risk = float(positive_proba(risk_task["model"], X[risk_task["columns"]])[0])
        threshold = float(risk_task["threshold"])
        early = float(risk_task["early_warning"]["threshold"])
        level = "high" if risk >= threshold else "elevated" if risk >= early else "low"

        # RUL is trained on failing lives only, so it always answers with some finite life.
        # It is reported only when the risk model flags the machine; for a worn but stable
        # machine it would otherwise invent a remaining life.
        rul: float | None = None
        if "rul" in self.bundle["tasks"] and level != "low":
            rul = float(np.clip(self._regress("rul", X)[0], 0.0, RUL_CAP_H))

        completeness = 1.0 - float(
            np.nanmean(
                [
                    X[f"{m}__missing60"].iloc[0]
                    for m in (
                        "temperature_c",
                        "vibration_mm_s",
                        "pressure_bar",
                        "current_a",
                        "power_kw",
                        "rpm",
                    )
                ]
            )
        )
        row = X.iloc[0]
        checked = [c for c in self._ranges if pd.notna(row[c])]
        outside = sum(
            1 for c in checked if not (self._ranges[c][0] <= float(row[c]) <= self._ranges[c][1])
        )
        ood = outside / max(1, len(checked))
        confidence = (
            "high"
            if completeness >= 0.9 and ood <= 0.1
            else "medium"
            if completeness >= 0.6 and ood <= 0.3
            else "low"
        )
        return Prediction(
            model_version=self.version,
            window_end=minutely.index[-1].isoformat(),
            temperature=forecasts["forecast_temperature"],
            vibration=forecasts["forecast_vibration"],
            degradation=round(degradation, 4),
            failure_risk=round(risk, 4),
            failure_risk_level=level,
            rul_hours=None if rul is None else round(rul, 1),
            rul_capped=rul is not None and rul >= RUL_CAP_H - 0.05,
            confidence=confidence,
            data_completeness=round(completeness, 3),
            out_of_range_features=round(ood, 3),
        )


def _round(v: float | None) -> float | None:
    return None if v is None else round(v, 3)


def _completeness(normalized: pd.DataFrame, minutes: int = 60) -> float:
    sensors = [m for m in METRICS if m != "utilization_pct"]
    recent = normalized[sensors].iloc[-minutes:]
    return float(1.0 - recent.isna().to_numpy().mean()) if len(recent) else 0.0


def assess(
    predictor: "Predictor", readings: pd.DataFrame, limits: Limits, machine_type: str
) -> AnomalyResult | None:
    """Anomaly / novelty assessment with the bundle's anomaly layer (None for M4 bundles or
    when the current life has less than MIN_HISTORY_MIN minutes of data)."""
    layer = predictor.bundle.get("anomaly")
    if not layer:
        return None
    lives = split_lives(readings)
    if not lives:
        return None
    minutely = to_minutely(lives[-1])
    if len(minutely) < MIN_HISTORY_MIN:
        return None
    normalized = normalize(minutely, limits)
    completeness = _completeness(normalized)
    feats = build_features(normalized, machine_type)
    guard = layer["guard"].check(feats.iloc[[-1]][FEATURE_COLUMNS])
    model = layer["models"].get(machine_type)
    assessment = model.assess(normalized) if model is not None else None
    novelty = None
    if assessment is not None and assessment.severity != "normal":
        library = layer["libraries"].get(machine_type)
        if library is not None:
            z = model._matrix(model.inputs(normalized).iloc[[-1]])[0]
            novelty = library.nearest(z)
    status, alert, reasons = classify(assessment, guard, novelty, completeness)
    severity = assessment.severity if assessment else "normal"
    category = assessment.category if assessment else "none"
    fast = transient_check(lives[-1], limits) if "n_readings" in readings else None
    if fast is not None and fast.get("flagged"):
        # A rapid transient seen in the full-rate data. It raises the severity; when the
        # minute-level models saw nothing, it names the anomaly and marks the situation
        # uncertain (the models' view and the high-frequency view disagree).
        top = fast["sensors"][0]
        reasons = [
            f"rapid change within a minute: {top['sensor'].split('_')[0]} range "
            f"{top['ratio']}x its usual threshold (high-frequency path)",
            *reasons,
        ]
        if SEVERITY_RANK[fast["severity"]] > SEVERITY_RANK[severity]:
            severity = fast["severity"]
        if category == "none":
            category = "rapid_transient"
            if status == "known_operating":
                status = "uncertain"
    return AnomalyResult(
        model_version=predictor.version,
        window_end=minutely.index[-1].isoformat(),
        severity=severity,
        status=status,
        category=category,
        alert=alert,
        reasons=reasons,
        votes={
            "warning": assessment.votes_warning if assessment else 0,
            "critical": assessment.votes_critical if assessment else 0,
        },
        scores=assessment.scores if assessment else {},
        contributions=assessment.contributions if assessment else [],
        residuals=assessment.residuals if assessment else {},
        guard=guard,
        novelty=None
        if novelty is None
        else {
            "distance": round(novelty[0], 3),
            "threshold": round(novelty[1], 3),
            "nearest_known": novelty[2],
        },
        data_completeness=round(completeness, 3),
        fast_path=fast,
    )
