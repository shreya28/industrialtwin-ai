"""Out-of-distribution detection and known-versus-unseen fault patterns.

M4 lesson: a fault three times faster than any training life produced readings whose
*individual* features stayed inside the training ranges, so the per-feature confidence
check stayed "high" while the predictions lagged. Two mechanisms address that, **without
changing any prediction score**:

- ``DistributionGuard`` scores the *joint* M4 feature vector against the training rows
  (Isolation Forest and a shrunk-covariance Mahalanobis distance in PCA space). Outside →
  the M4 predictions for that minute are flagged as uncertain.
- ``FaultLibrary`` remembers the detector-space vectors of the labelled fault minutes seen
  in training. An anomaly close to them is a *known* fault pattern (and names the nearest
  one); far from all of them it is a *previously unseen* pattern → investigation alert.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.covariance import LedoitWolf
from sklearn.decomposition import PCA
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler

from industrialtwin_ml.anomaly import Assessment

GUARD_QUANTILE = 0.995
NOVELTY_QUANTILE = 0.95
MAX_PROTOTYPES = 4
PROTOTYPE_MIN_POINTS = 15
# Smallest prototype radius on the unit sphere (chord 0.3 = ~17 degrees): episodes of one
# fault in different machine contexts (healthy vs worn) must still match. Tuned on
# synthetic data; see the leave-one-fault-out evaluation for its effect.
MIN_RADIUS = 0.3
MIN_COMPLETENESS = 0.6

Status = Literal["known_operating", "known_fault", "unseen_pattern", "uncertain"]


@dataclass
class DistributionGuard:
    """Is a feature vector inside the joint distribution the M4 models were trained on?"""

    columns: list[str]
    seed: int = 42
    imputer: SimpleImputer | None = None
    scaler: StandardScaler | None = None
    pca: PCA | None = None
    covariance: LedoitWolf | None = None
    iforest: IsolationForest | None = None
    thresholds: dict[str, float] = field(default_factory=dict)

    def _z(self, X: pd.DataFrame) -> np.ndarray:
        assert self.imputer is not None and self.scaler is not None
        return np.asarray(self.scaler.transform(self.imputer.transform(X[self.columns])))

    def fit(self, train: pd.DataFrame, validation: pd.DataFrame) -> "DistributionGuard":
        self.imputer = SimpleImputer(strategy="median", keep_empty_features=True).fit(
            train[self.columns]
        )
        self.scaler = StandardScaler().fit(self.imputer.transform(train[self.columns]))
        Z = self._z(train)
        self.pca = PCA(n_components=min(20, Z.shape[1]), random_state=self.seed).fit(Z)
        self.covariance = LedoitWolf().fit(self.pca.transform(Z))
        self.iforest = IsolationForest(n_estimators=200, random_state=self.seed).fit(Z)
        val = self.scores(validation)
        self.thresholds = {k: float(np.quantile(v, GUARD_QUANTILE)) for k, v in val.items()}
        return self

    def scores(self, X: pd.DataFrame) -> dict[str, np.ndarray]:
        assert self.pca is not None and self.covariance is not None and self.iforest is not None
        Z = self._z(X)
        return {
            "isolation_forest": -self.iforest.score_samples(Z),
            "mahalanobis": np.sqrt(self.covariance.mahalanobis(self.pca.transform(Z))),
        }

    def check(self, X: pd.DataFrame) -> dict[str, Any]:
        """Last row: scores, thresholds and whether it is outside the training distribution."""
        s = self.scores(X.iloc[[-1]])
        detail = {
            k: {"score": round(float(v[0]), 4), "threshold": round(self.thresholds[k], 4)}
            for k, v in s.items()
        }
        outside = any(float(v[0]) > self.thresholds[k] for k, v in s.items())
        return {"outside": outside, "detectors": detail}


def _direction(points: np.ndarray) -> np.ndarray:
    """Unit-length deviation vectors: the *pattern* of a fault (which sensors move, which
    way), independent of how strong this particular episode is."""
    norms = np.linalg.norm(points, axis=1, keepdims=True)
    return np.asarray(points / np.maximum(norms, 1e-9))


@dataclass
class FaultLibrary:
    """Known fault patterns of one machine type, one prototype per fault label.

    A prototype is the mean *direction* of that fault's training minutes (unit deviation
    vectors) and a radius covering ``NOVELTY_QUANTILE`` of them. Matching by direction means
    a stronger or weaker episode of a known fault still matches; a fault that moves a
    different combination of sensors falls outside every prototype -> unseen. Unlike
    nearest-neighbour spacing, the radius does not shrink as more training data is added.
    """

    labels: list[str]  # fault label of each prototype
    centroids: np.ndarray  # one unit vector per prototype
    radii: np.ndarray
    sizes: list[int]

    @classmethod
    def build(
        cls, points: np.ndarray, labels: list[str], min_points: int = 10, seed: int = 42
    ) -> "FaultLibrary | None":
        """Up to ``MAX_PROTOTYPES`` prototypes per fault (k-means on directions): a fault's
        signature changes while it unfolds (onset vs established), so one mean direction
        would be too coarse."""
        unit = _direction(points) if len(points) else points
        names, centroids, radii, sizes = [], [], [], []
        for label in sorted(set(labels)):
            members = unit[[i for i, lab in enumerate(labels) if lab == label]]
            if len(members) < min_points:
                continue
            k = int(min(MAX_PROTOTYPES, max(1, len(members) // PROTOTYPE_MIN_POINTS)))
            assign = KMeans(n_clusters=k, n_init=10, random_state=seed).fit_predict(members)
            for c in range(k):
                group = members[assign == c]
                if len(group) < 3:
                    continue
                centroid = _direction(group.mean(axis=0, keepdims=True))[0]
                dist = np.linalg.norm(group - centroid, axis=1)
                names.append(label)
                centroids.append(centroid)
                radii.append(max(MIN_RADIUS, float(np.quantile(dist, NOVELTY_QUANTILE))))
                sizes.append(len(group))
        if not names:
            return None
        return cls(names, np.vstack(centroids), np.asarray(radii), sizes)

    def nearest(self, z: np.ndarray) -> tuple[float, float, str]:
        """(distance, radius, label) of the closest prototype that contains ``z``; if none
        contains it, of the closest prototype overall (then distance > radius = unseen)."""
        u = _direction(z.reshape(1, -1))[0]
        dist = np.linalg.norm(self.centroids - u, axis=1)
        inside = np.flatnonzero(dist <= self.radii)
        i = int(inside[np.argmin(dist[inside])]) if len(inside) else int(np.argmin(dist))
        return float(dist[i]), float(self.radii[i]), self.labels[i]


def classify(
    assessment: Assessment | None,
    guard: dict[str, Any] | None,
    novelty: tuple[float, float, str] | None,
    completeness: float,
) -> tuple[Status, bool, list[str]]:
    """Status, whether to raise an investigation alert, and the reasons (plain language).

    ``novelty``: (distance to the best-matching known fault prototype, its radius, its
    label) or None when the machine type has no fault library.
    """
    reasons: list[str] = []
    if assessment is None or completeness < MIN_COMPLETENESS:
        reasons.append(
            f"only {completeness:.0%} of recent sensor data available"
            if assessment is not None
            else "not enough recent data to assess"
        )
        return "uncertain", False, reasons
    outside = bool(guard and guard["outside"])
    if outside:
        reasons.append(
            "operating data is outside the distribution the prediction models were trained "
            "on; their predictions are uncertain"
        )
    if assessment.severity == "normal":
        if outside:
            return "uncertain", True, reasons
        return "known_operating", False, ["behaviour matches normal operation at this load"]
    if novelty is None:
        reasons.append("no known fault patterns for this machine type")
        return "unseen_pattern", True, reasons
    distance, threshold, label = novelty
    if distance <= threshold and not outside:
        reasons.append(f"resembles a known fault pattern ({label.replace('_', ' ')})")
        return "known_fault", False, reasons
    reasons.append(
        "does not resemble any fault pattern seen in training"
        if distance > threshold
        else f"closest known pattern: {label.replace('_', ' ')}"
    )
    return "unseen_pattern", True, reasons
