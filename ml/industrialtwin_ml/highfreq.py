"""High-frequency path: rapid transients that minute-level values can hide.

The models see one value per minute. A fault that lasts seconds (a pressure dip, a current
spike) can fall between two minute values, or shift a minute's *mean* only slightly. The
minute aggregates keep each minute's ``min``/``max`` from every raw reading, so the
within-minute **range** still shows it.

For each sensor, the range of the latest complete minutes (on the limit-normalised scale,
so all machines read alike) is compared with the same machine's own recent baseline:
median + K x MAD (scaled to a standard deviation) of the earlier minutes in the window.
Robust statistics keep the baseline from absorbing occasional transients, and the minutes
being judged are never part of their own baseline.

Needs high-frequency data: minutes with at least ``MIN_READINGS`` raw readings, and
``BASELINE_MINUTES`` of them for a baseline. Historian history (one reading per minute)
gives no within-minute range, so the path is inactive there; it does not need training.
"""

from typing import Any

import numpy as np
import pandas as pd

from industrialtwin_ml.anomaly import SENSORS
from industrialtwin_ml.config import METRICS
from industrialtwin_ml.data import Limits
from industrialtwin_ml.features import normalize

MIN_READINGS = 10  # raw readings a minute needs for a meaningful within-minute range
BASELINE_MINUTES = 60
RECENT_MINUTES = 2  # latest complete minutes judged each cycle
K = 6.0  # threshold in robust standard deviations
CRITICAL_RATIO = 2.0  # range >= 2x the threshold -> critical
MIN_RANGE = 0.02  # ignore ranges below 2 % of the limit scale (sensor noise)
MAD_TO_SD = 1.4826


def _ranges(minutes: pd.DataFrame, limits: Limits) -> pd.DataFrame:
    """Within-minute range per sensor on the limit scale. Normalisation is increasing and
    affine per metric, so normalised max - normalised min is the normalised range."""
    hi = normalize(pd.DataFrame({m: minutes[f"{m}__max"] for m in METRICS}), limits)
    lo = normalize(pd.DataFrame({m: minutes[f"{m}__min"] for m in METRICS}), limits)
    return (hi[list(SENSORS)] - lo[list(SENSORS)]).abs()


def transient_check(minutes: pd.DataFrame, limits: Limits) -> dict[str, Any]:
    """Judge the latest ``RECENT_MINUTES`` complete minutes of one machine's aggregates."""
    if "n_readings" not in minutes:
        return {"active": False, "reason": "no minute aggregates"}
    hf = minutes[minutes["n_readings"] >= MIN_READINGS]
    if len(hf) < BASELINE_MINUTES + RECENT_MINUTES:
        return {
            "active": False,
            "reason": f"needs {BASELINE_MINUTES + RECENT_MINUTES} minutes of high-frequency "
            f"data, has {len(hf)}",
        }
    ranges = _ranges(hf, limits)
    base, recent = ranges.iloc[:-RECENT_MINUTES], ranges.iloc[-RECENT_MINUTES:]
    recent_minutes = pd.DatetimeIndex(recent.index)
    flagged: list[dict[str, Any]] = []
    for s in SENSORS:
        b = base[s].dropna().to_numpy(dtype=float)
        r = recent[s].to_numpy(dtype=float)
        if len(b) < BASELINE_MINUTES // 2 or np.isnan(r).all():
            continue
        median = float(np.median(b))
        spread = max(float(np.median(np.abs(b - median))) * MAD_TO_SD, 1e-6)
        threshold = max(median + K * spread, MIN_RANGE)
        i = int(np.nanargmax(r))
        if r[i] > threshold:
            flagged.append(
                {
                    "sensor": s,
                    "range": round(float(r[i]), 4),
                    "baseline": round(median, 4),
                    "threshold": round(threshold, 4),
                    "ratio": round(float(r[i]) / threshold, 2),
                    "minute": recent_minutes[i].isoformat(),
                }
            )
    flagged.sort(key=lambda f: -float(f["ratio"]))
    top_ratio = float(flagged[0]["ratio"]) if flagged else 0.0
    severity = "normal" if not flagged else "critical" if top_ratio >= CRITICAL_RATIO else "warning"
    return {
        "active": True,
        "flagged": bool(flagged),
        "severity": severity,
        "sensors": flagged,
        "baseline_minutes": len(base),
        "minutes_judged": [t.isoformat() for t in recent_minutes],
    }


__all__ = ["transient_check"]
