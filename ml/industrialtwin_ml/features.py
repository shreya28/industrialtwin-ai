"""Feature engineering. Every feature at minute t uses only readings at or before t.

1. Normalise each metric against the machine's own limits, so one model serves machines
   with very different ranges (a 60 rpm gearbox and a 3000 rpm pump):
     - high-limited metrics (temperature, vibration, current, power): the twin's scale —
       0 at (warn - 2*span), 2/3 at the warning limit, 1 at the alarm limit;
     - two-sided metrics (pressure, rpm): 0 at warn_low, 1 at warn_high;
     - utilisation: fraction 0..1.
2. Bridge short sensor gaps (forward-fill <= 5 min); longer gaps stay missing and are
   imputed by the model pipeline (median from the training set + missing indicators).
3. Rolling statistics over the last 15 and 60 minutes, 60-minute slope and change, and
   the fraction of the last hour that was missing — plus the machine type.
"""

import numpy as np
import pandas as pd

from industrialtwin_ml.config import (
    FFILL_LIMIT_MIN,
    MACHINE_TYPES,
    METRICS,
    MIN_HISTORY_MIN,
    TREND_WINDOW_MIN,
    WINDOWS_MIN,
)
from industrialtwin_ml.data import Limits

HIGH_LIMITED = ("temperature_c", "vibration_mm_s", "current_a", "power_kw")
TWO_SIDED = ("pressure_bar", "rpm")


class FeatureValidationError(ValueError):
    pass


def normalize(frame: pd.DataFrame, limits: Limits) -> pd.DataFrame:
    """Limit-relative metrics. A metric without usable limits becomes all-NaN (imputed)."""
    out = pd.DataFrame(index=frame.index)
    for m in METRICS:
        v = frame[m].astype(float)
        lim = limits.get(m, {})
        if m in HIGH_LIMITED:
            warn, alarm = lim.get("warn_high"), lim.get("alarm_high")
            if warn is not None and alarm is not None and alarm > warn:
                span = alarm - warn
                out[m] = (v - (warn - 2 * span)) / (3 * span)
                continue
        elif m in TWO_SIDED:
            lo, hi = lim.get("warn_low"), lim.get("warn_high")
            if lo is not None and hi is not None and hi > lo:
                out[m] = (v - lo) / (hi - lo)
                continue
        elif m == "utilization_pct":
            out[m] = v / 100.0
            continue
        out[m] = np.nan
    return out


def denormalize(metric: str, ratio: float, limits: Limits) -> float | None:
    """Inverse of ``normalize`` for one value (used to report forecasts in real units)."""
    lim = limits.get(metric, {})
    if metric in HIGH_LIMITED:
        warn, alarm = lim.get("warn_high"), lim.get("alarm_high")
        if warn is None or alarm is None or alarm <= warn:
            return None
        span = alarm - warn
        return warn - 2 * span + ratio * 3 * span
    if metric in TWO_SIDED:
        lo, hi = lim.get("warn_low"), lim.get("warn_high")
        if lo is None or hi is None or hi <= lo:
            return None
        return lo + ratio * (hi - lo)
    return ratio * 100.0


def _slope_per_hour(series: pd.Series, window: int, min_periods: int | None = None) -> pd.Series:
    """Least-squares slope over the trailing window, in units per hour (NaN-tolerant)."""
    x = pd.Series(np.arange(len(series), dtype=float), index=series.index)
    x = x.where(series.notna())
    mp = window // 2 if min_periods is None else min_periods
    mean_x = x.rolling(window, min_periods=mp).mean()
    mean_y = series.rolling(window, min_periods=mp).mean()
    cov = (x * series).rolling(window, min_periods=mp).mean() - mean_x * mean_y
    var = (x * x).rolling(window, min_periods=mp).mean() - mean_x**2
    return (cov / var.replace(0, np.nan)) * 60.0


def feature_columns() -> list[str]:
    cols: list[str] = []
    for m in METRICS:
        cols.append(f"{m}__last")
        for w in WINDOWS_MIN:
            cols += [f"{m}__mean{w}", f"{m}__std{w}"]
        cols += [f"{m}__min60", f"{m}__max60", f"{m}__slope60", f"{m}__delta60", f"{m}__missing60"]
        cols += [f"{m}__mean{TREND_WINDOW_MIN}", f"{m}__slope{TREND_WINDOW_MIN}"]
    cols += [f"type__{t}" for t in MACHINE_TYPES]
    return cols


FEATURE_COLUMNS: list[str] = feature_columns()


def build_features(normalized: pd.DataFrame, machine_type: str) -> pd.DataFrame:
    """Features for every minute of one continuous life (minutely, normalised frame)."""
    feats: dict[str, pd.Series] = {}
    filled = normalized.ffill(limit=FFILL_LIMIT_MIN)
    for m in METRICS:
        s = filled[m]
        feats[f"{m}__last"] = s
        for w in WINDOWS_MIN:
            feats[f"{m}__mean{w}"] = s.rolling(w, min_periods=max(2, w // 3)).mean()
            feats[f"{m}__std{w}"] = s.rolling(w, min_periods=max(2, w // 3)).std()
        feats[f"{m}__min60"] = s.rolling(60, min_periods=20).min()
        feats[f"{m}__max60"] = s.rolling(60, min_periods=20).max()
        feats[f"{m}__slope60"] = _slope_per_hour(s, 60)
        feats[f"{m}__delta60"] = s - s.shift(60)
        feats[f"{m}__missing60"] = (
            normalized[m].isna().astype(float).rolling(60, min_periods=1).mean()
        )
        # Available from 1 h of history; estimated over up to 6 h as the life goes on.
        w = TREND_WINDOW_MIN
        feats[f"{m}__mean{w}"] = s.rolling(w, min_periods=60).mean()
        feats[f"{m}__slope{w}"] = _slope_per_hour(s, w, min_periods=60)
    for t in MACHINE_TYPES:
        feats[f"type__{t}"] = pd.Series(float(machine_type == t), index=normalized.index)
    out = pd.DataFrame(feats, index=normalized.index)[FEATURE_COLUMNS]
    # Rows without enough history are dropped by the caller via this mask.
    out["_history_min"] = np.arange(1, len(out) + 1, dtype=float)
    return out


def usable(features: pd.DataFrame) -> pd.Series:
    """Rows with at least MIN_HISTORY_MIN minutes of history behind them."""
    return features["_history_min"] >= MIN_HISTORY_MIN


def validate_features(features: pd.DataFrame) -> pd.DataFrame:
    """Check schema and values before training or prediction; return the model columns."""
    missing = [c for c in FEATURE_COLUMNS if c not in features.columns]
    if missing:
        raise FeatureValidationError(f"missing feature columns: {missing[:5]}")
    X = features[FEATURE_COLUMNS]
    non_numeric = [c for c in FEATURE_COLUMNS if not pd.api.types.is_numeric_dtype(X[c])]
    if non_numeric:
        raise FeatureValidationError(f"non-numeric features: {non_numeric[:5]}")
    values = X.to_numpy(dtype=float)
    if np.isinf(values).any():
        raise FeatureValidationError("features contain infinite values")
    # Normalised values far outside the limit scale mean corrupt input, not a fault.
    level_cols = [i for i, c in enumerate(FEATURE_COLUMNS) if c.endswith(("__last", "__mean15"))]
    level = values[:, level_cols]
    if np.nanmax(np.abs(level), initial=0.0) > 50:
        raise FeatureValidationError("normalised sensor values are implausibly large")
    return X
