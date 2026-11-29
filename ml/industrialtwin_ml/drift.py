"""Drift detection: did the data (or the model's errors) change since training?

- **Feature distribution drift** — Population Stability Index (PSI) against reference
  quantile bins saved at training time, plus a two-sample Kolmogorov-Smirnov test against
  a stored reference sample. PSI < 0.1 is usually read as stable, 0.1-0.25 as moderate and
  > 0.25 as a major shift (conventional rule of thumb, not a statistical test).
- **Online change detection** — ADWIN (Bifet & Gavaldà, 2007): keeps a window of a stream
  and drops its older part when the two parts' means differ by more than a bound that holds
  with probability 1 - delta. Used on prediction errors, on anomaly scores (sensor
  behaviour) and, in simulation only, on the error against ground-truth health (concept
  drift, which needs labelled outcomes).
"""

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import ks_2samp

PSI_MODERATE = 0.1
PSI_MAJOR = 0.25
KS_ALPHA = 0.01
# Minute data is strongly autocorrelated; the KS test assumes independent samples. Testing
# every 10th minute keeps its p-values from being wildly over-confident.
KS_STRIDE = 10
REFERENCE_BINS = 10
REFERENCE_SAMPLE = 2000
_EPS = 1e-4


@dataclass
class Reference:
    """Training-time distribution of one feature."""

    edges: list[float]  # interior quantile cut points
    proportions: list[float]  # share of training values per bin (len(edges) + 1)
    sample: list[float]  # random sample for the KS test

    @classmethod
    def fit(cls, values: pd.Series, seed: int = 42) -> "Reference | None":
        v = values.dropna().to_numpy(dtype=float)
        if len(v) < 50:
            return None
        edges = np.unique(np.quantile(v, np.linspace(0, 1, REFERENCE_BINS + 1)[1:-1]))
        counts = np.bincount(np.searchsorted(edges, v, side="right"), minlength=len(edges) + 1)
        sample = np.random.default_rng(seed).choice(v, min(REFERENCE_SAMPLE, len(v)), replace=False)
        return cls(
            edges=[float(e) for e in edges],
            proportions=[float(c) / len(v) for c in counts],
            sample=[float(s) for s in sample],
        )


def psi(reference: Reference, values: np.ndarray) -> float:
    """Population Stability Index of ``values`` against the reference bins."""
    v = values[np.isfinite(values)]
    counts = np.bincount(
        np.searchsorted(np.asarray(reference.edges), v, side="right"),
        minlength=len(reference.edges) + 1,
    )
    actual = np.maximum(counts / max(len(v), 1), _EPS)
    expected = np.maximum(np.asarray(reference.proportions), _EPS)
    return float(np.sum((actual - expected) * np.log(actual / expected)))


def feature_drift(
    references: dict[str, Reference], current: pd.DataFrame, min_rows: int = 60
) -> list[dict[str, Any]]:
    """PSI and KS per feature for a recent window. Bonferroni-corrected KS p-values."""
    rows = []
    tested = [c for c in references if c in current and current[c].notna().sum() >= min_rows]
    for col in tested:
        ref = references[col]
        values = current[col].dropna().to_numpy(dtype=float)
        stat = psi(ref, values)
        ks = ks_2samp(values[::KS_STRIDE], np.asarray(ref.sample))
        p = min(1.0, float(ks.pvalue) * len(tested))
        level = "major" if stat >= PSI_MAJOR else "moderate" if stat >= PSI_MODERATE else "stable"
        rows.append(
            {
                "feature": col,
                "psi": round(stat, 4),
                "ks_statistic": round(float(ks.statistic), 4),
                "ks_p_value": p,
                "level": level,
                # Drifted only when both agree: PSI magnitude and a significant KS test.
                "drifted": level != "stable" and p < KS_ALPHA,
            }
        )
    return sorted(rows, key=lambda r: -float(r["psi"]))


@dataclass
class Adwin:
    """ADWIN change detector over a bounded window (exact split search).

    ``add`` returns True when the mean of the recent part of the window differs from the
    older part by more than the ADWIN bound; the older part is then dropped. The bound
    (variance form, Bifet & Gavaldà 2007, eq. 3) does not assume values in [0, 1].
    """

    delta: float = 0.002
    max_window: int = 500
    min_split: int = 10
    window: deque[float] = field(default_factory=deque)
    changes: int = 0
    last_change: dict[str, float] | None = None

    def add(self, x: float) -> bool:
        if not math.isfinite(x):
            return False
        self.window.append(float(x))
        if len(self.window) > self.max_window:
            self.window.popleft()
        n = len(self.window)
        if n < 2 * self.min_split:
            return False
        values = np.asarray(self.window)
        prefix = np.cumsum(values)
        variance = float(np.var(values))
        log_term = math.log(2.0 / (self.delta / math.log(n)))
        cuts = np.arange(self.min_split, n - self.min_split + 1)
        n0 = cuts.astype(float)
        n1 = n - n0
        mean0 = prefix[cuts - 1] / n0
        mean1 = (prefix[-1] - prefix[cuts - 1]) / n1
        m = 1.0 / (1.0 / n0 + 1.0 / n1)
        eps = np.sqrt(2.0 / m * variance * log_term) + 2.0 / (3.0 * m) * log_term
        excess = np.abs(mean1 - mean0) - eps
        if not (excess > 0).any():
            return False
        cut = int(cuts[int(np.argmax(excess))])
        older = values[:cut]
        recent = values[cut:]
        self.last_change = {
            "older_mean": float(np.mean(older)),
            "recent_mean": float(np.mean(recent)),
            "older_n": float(len(older)),
            "recent_n": float(len(recent)),
        }
        self.window = deque(recent.tolist())
        self.changes += 1
        return True

    @property
    def mean(self) -> float:
        return float(np.mean(self.window)) if self.window else float("nan")
