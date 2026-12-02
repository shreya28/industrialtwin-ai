"""Multivariate anomaly detection: a model of *normal behaviour at the current load*.

Sensors are not judged one at a time against fixed limits. For each machine type:

1. **Load conditioning.** A linear model per sensor predicts its normal level from the
   operating point (utilisation, speed). The residual — reading minus what is normal at
   this load — removes load-driven swings, which dominated the M4 fast-fault window.
2. **Detector inputs** are the standardised residuals and short-term variability of five
   sensors (temperature, vibration, pressure, current, power): ten correlated features.
3. **Three detectors** score the joint vector:
   - Isolation Forest (tree-based isolation),
   - robust Mahalanobis distance (Minimum Covariance Determinant): multivariate statistics
     that use the correlation between sensors,
   - an autoencoder (MLP 10-16-4-16-10) trained to reconstruct normal vectors.
4. **Thresholds** come from held-out normal data (99th / 99.9th percentile per detector);
   an anomaly needs at least two of three detectors to agree, which limits false alarms.
5. **Contributions** per sensor come from SHAP values of the Isolation Forest. They say
   which readings made this minute look unusual (association), not what caused the fault.

Only backward-looking rolling windows are used, so scores never use future data.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
import pandas as pd
from sklearn.covariance import MinCovDet
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler

SENSORS: tuple[str, ...] = (
    "temperature_c",
    "vibration_mm_s",
    "pressure_bar",
    "current_a",
    "power_kw",
)
OPERATING: tuple[str, ...] = ("utilization_pct", "rpm")
LEVEL_WINDOW_MIN = 5  # smooth minute means a little before comparing with normal
VARIABILITY_WINDOW_MIN = 15
DETECTOR_COLUMNS: list[str] = [f"{s}:residual" for s in SENSORS] + [
    f"{s}:variability" for s in SENSORS
]
DETECTORS: tuple[str, ...] = ("isolation_forest", "mahalanobis", "autoencoder")
WARNING_QUANTILE = 0.99
CRITICAL_QUANTILE = 0.999
MIN_VOTES = 2  # detectors that must agree

Severity = Literal["normal", "warning", "critical"]
Category = Literal[
    "none",
    "vibration",
    "thermal",
    "pressure",
    "power",
    "mechanical_electrical",
    "data_quality",
]
SENSOR_GROUP = {
    "temperature_c": "thermal",
    "vibration_mm_s": "vibration",
    "pressure_bar": "pressure",
    "current_a": "power",
    "power_kw": "power",
}


def operating_inputs(normalized: pd.DataFrame) -> pd.DataFrame:
    """Smoothed operating point (backward-looking)."""
    smooth = normalized[list(OPERATING)].rolling(LEVEL_WINDOW_MIN, min_periods=3).mean()
    return smooth.assign(
        utilization_sq=smooth["utilization_pct"] ** 2,
        utilization_rpm=smooth["utilization_pct"] * smooth["rpm"],
    )


def sensor_inputs(normalized: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Smoothed sensor levels and short-term variability (backward-looking)."""
    sensors = normalized[list(SENSORS)]
    level = sensors.rolling(LEVEL_WINDOW_MIN, min_periods=3).mean()
    variability = sensors.rolling(VARIABILITY_WINDOW_MIN, min_periods=5).std()
    return level, variability


@dataclass
class Assessment:
    """Detector output for one minute (the latest one passed in)."""

    severity: Severity
    votes_warning: int
    votes_critical: int
    scores: dict[str, dict[str, float]]  # detector -> {score, warning, critical}
    category: Category = "none"
    contributions: list[dict[str, Any]] = field(default_factory=list)  # [{sensor, share}]
    residuals: dict[str, float] = field(default_factory=dict)  # sensor -> standardised


class InsufficientNormalDataError(ValueError):
    """Too little scorable normal data to fit a machine type's model or its thresholds."""


@dataclass
class NormalBehaviourModel:
    """Model of one machine type's normal behaviour; fitted on normal minutes only."""

    machine_type: str
    seed: int = 42
    residual_models: dict[str, LinearRegression] = field(default_factory=dict)
    scaler: StandardScaler | None = None
    iforest: IsolationForest | None = None
    mcd: MinCovDet | None = None
    autoencoder: MLPRegressor | None = None
    thresholds: dict[str, tuple[float, float]] = field(default_factory=dict)
    fill: dict[str, float] = field(default_factory=dict)
    n_train: int = 0
    n_validation: int = 0

    # --- features -------------------------------------------------------------------------

    def _raw(self, normalized: pd.DataFrame) -> pd.DataFrame:
        """Residuals (before standardisation) and variability."""
        op = operating_inputs(normalized)
        level, variability = sensor_inputs(normalized)
        out = {}
        for s in SENSORS:
            model = self.residual_models.get(s)
            rows = op.notna().all(axis=1) & level[s].notna()
            expected = pd.Series(np.nan, index=normalized.index)
            if model is not None and rows.any():
                expected[rows] = model.predict(op[rows].to_numpy())
            out[f"{s}:residual"] = level[s] - expected
            out[f"{s}:variability"] = variability[s]
        return pd.DataFrame(out, index=normalized.index)[DETECTOR_COLUMNS]

    def inputs(self, normalized: pd.DataFrame) -> pd.DataFrame:
        """Detector inputs; rows without an operating point stay NaN (not scored)."""
        return self._raw(normalized)

    def _matrix(self, X: pd.DataFrame) -> np.ndarray:
        assert self.scaler is not None
        filled = X.fillna(self.fill)
        return np.asarray(self.scaler.transform(filled.to_numpy(dtype=float)))

    # --- fitting --------------------------------------------------------------------------

    def fit(
        self,
        train: list[tuple[pd.DataFrame, pd.Series]],
        validation: list[tuple[pd.DataFrame, pd.Series]],
    ) -> "NormalBehaviourModel":
        """``train`` / ``validation``: (normalised minute frame of a whole life, boolean mask of
        its *normal* minutes). Rolling windows run over the whole life; only masked minutes
        are learned from. Validation sets the thresholds and is never used for fitting."""
        op = pd.concat([operating_inputs(f)[m] for f, m in train])
        level = pd.concat([sensor_inputs(f)[0][m] for f, m in train])
        for s in SENSORS:
            rows = op.notna().all(axis=1) & level[s].notna()
            if rows.sum() >= 30:
                self.residual_models[s] = LinearRegression().fit(
                    op[rows].to_numpy(), level[s][rows].to_numpy()
                )
        X = pd.concat([self._raw(f)[m] for f, m in train]).dropna(how="all")
        X = X[X[[f"{s}:residual" for s in SENSORS]].notna().any(axis=1)]
        self.fill = {c: float(X[c].median()) for c in X.columns if X[c].notna().any()}
        for c in DETECTOR_COLUMNS:
            self.fill.setdefault(c, 0.0)
        self.scaler = StandardScaler().fit(X.fillna(self.fill).to_numpy(dtype=float))
        Z = self._matrix(X)
        self.n_train = len(Z)
        self.iforest = IsolationForest(n_estimators=200, random_state=self.seed).fit(Z)
        self.mcd = MinCovDet(random_state=self.seed, support_fraction=0.9).fit(Z)
        self.autoencoder = MLPRegressor(
            hidden_layer_sizes=(16, 4, 16),
            activation="tanh",
            max_iter=1000,
            early_stopping=True,
            random_state=self.seed,
        ).fit(Z, Z)
        V = pd.concat([self._raw(f)[m] for f, m in validation]).dropna(how="all")
        V = V[V[[f"{s}:residual" for s in SENSORS]].notna().any(axis=1)]
        self.n_validation = len(V)
        if V.empty:
            raise InsufficientNormalDataError(
                f"{self.machine_type}: no scorable normal validation minutes"
            )
        scores = self.detector_scores(V)
        self.thresholds = {
            d: (
                float(np.quantile(scores[d], WARNING_QUANTILE)),
                float(np.quantile(scores[d], CRITICAL_QUANTILE)),
            )
            for d in DETECTORS
        }
        return self

    # --- scoring --------------------------------------------------------------------------

    def detector_scores(self, X: pd.DataFrame) -> dict[str, np.ndarray]:
        """Higher = more unusual, for every row of ``X``."""
        assert self.iforest is not None and self.mcd is not None and self.autoencoder is not None
        Z = self._matrix(X)
        recon = self.autoencoder.predict(Z)
        return {
            "isolation_forest": -self.iforest.score_samples(Z),
            "mahalanobis": np.sqrt(self.mcd.mahalanobis(Z)),
            "autoencoder": np.mean((recon - Z) ** 2, axis=1),
        }

    def severity(self, scores: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Per row: votes above warning, votes above critical, severity code (0/1/2)."""
        warn = sum((scores[d] > self.thresholds[d][0]).astype(int) for d in DETECTORS)
        crit = sum((scores[d] > self.thresholds[d][1]).astype(int) for d in DETECTORS)
        code = np.where(crit >= MIN_VOTES, 2, np.where(warn >= MIN_VOTES, 1, 0))
        return np.asarray(warn), np.asarray(crit), code

    def contributions(self, X: pd.DataFrame) -> list[dict[str, Any]]:
        """Per-sensor share of what made the last row unusual (SHAP on the Isolation Forest).

        SHAP values explain the forest's normality score; negative values push a row towards
        "anomalous". Shares are the anomalous-direction attributions, summed per sensor and
        normalised to 1. They describe association with the score, not causation.
        """
        import shap  # heavy import, only needed for anomalous rows

        assert self.iforest is not None
        Z = self._matrix(X.iloc[[-1]])
        values = np.asarray(shap.TreeExplainer(self.iforest).shap_values(Z))[0]
        push = np.clip(-values, 0, None)
        per_sensor: dict[str, float] = {}
        for col, v in zip(DETECTOR_COLUMNS, push, strict=True):
            sensor = col.split(":")[0]
            per_sensor[sensor] = per_sensor.get(sensor, 0.0) + float(v)
        total = sum(per_sensor.values())
        if total <= 0:
            return []
        return sorted(
            ({"sensor": s, "share": round(v / total, 3)} for s, v in per_sensor.items() if v > 0),
            key=lambda c: -float(c["share"]),
        )

    def assess(self, normalized: pd.DataFrame) -> Assessment | None:
        """Assess the latest minute of a normalised minute frame (None if not scorable)."""
        X = self.inputs(normalized)
        last = X.iloc[[-1]]
        if last[[f"{s}:residual" for s in SENSORS]].isna().all(axis=1).iloc[0]:
            return None
        scores = self.detector_scores(last)
        warn, crit, code = self.severity(scores)
        levels: tuple[Severity, Severity, Severity] = ("normal", "warning", "critical")
        severity = levels[int(code[0])]
        stds = np.sqrt(self.scaler.var_) if self.scaler is not None else None
        residuals = {}
        for i, s in enumerate(SENSORS):
            v = last[f"{s}:residual"].iloc[0]
            if pd.notna(v) and stds is not None:
                residuals[s] = round(float((v - self.scaler.mean_[i]) / stds[i]), 2)  # type: ignore[union-attr]
        result = Assessment(
            severity=severity,
            votes_warning=int(warn[0]),
            votes_critical=int(crit[0]),
            scores={
                d: {
                    "score": round(float(scores[d][0]), 4),
                    "warning": round(self.thresholds[d][0], 4),
                    "critical": round(self.thresholds[d][1], 4),
                }
                for d in DETECTORS
            },
            residuals=residuals,
        )
        if severity != "normal":
            result.contributions = self.contributions(X)
            result.category = categorize(result.contributions)
        return result


def categorize(contributions: list[dict[str, Any]]) -> Category:
    """Name the anomaly after its top contributing sensor; "mechanical_electrical" when
    vibration and an electrical sensor (current/power) both contribute >= 25 %.

    (Group sums would favour the electrical group simply because it has two sensors.)"""
    if not contributions:
        return "data_quality"
    groups: dict[str, float] = {}
    for c in contributions:
        g = SENSOR_GROUP[str(c["sensor"])]
        groups[g] = groups.get(g, 0.0) + float(c["share"])
    if groups.get("vibration", 0) >= 0.25 and groups.get("power", 0) >= 0.25:
        return "mechanical_electrical"
    top = SENSOR_GROUP[str(contributions[0]["sensor"])]
    named: dict[str, Category] = {
        "vibration": "vibration",
        "thermal": "thermal",
        "pressure": "pressure",
        "power": "power",
    }
    return named[top]
