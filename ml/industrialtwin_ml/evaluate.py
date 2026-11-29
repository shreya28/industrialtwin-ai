"""Metrics. Regression: MAE, RMSE, R². Classification: precision, recall, F1, ROC-AUC, PR-AUC."""

import math
from typing import Any

import numpy as np
from sklearn.metrics import (
    average_precision_score,
    f1_score,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)


def _r(x: float) -> float:
    return round(float(x), 4)


def regression_metrics(
    y: np.ndarray, pred: np.ndarray, scale: np.ndarray | None = None
) -> dict[str, float]:
    """MAE/RMSE/R². ``scale`` converts errors to physical units per row (e.g. °C per unit)."""
    err = pred - y
    if scale is not None:
        err = err * scale
    return {
        "mae": _r(np.mean(np.abs(err))),
        "rmse": _r(math.sqrt(np.mean(err**2))),
        "r2": _r(r2_score(y, pred)),
        "n": len(y),
    }


def best_threshold(y: np.ndarray, proba: np.ndarray) -> float:
    """Threshold maximising Youden's J (TPR - FPR).

    Unlike max-F1 it does not depend on how common failures are in the tuning data, which
    differs from deployment (in training data most of a failing life is near its end, so
    max-F1 degenerates to "flag everything").
    """
    if len(np.unique(y)) < 2:
        return 0.5
    fpr, tpr, thresholds = roc_curve(y, proba)
    best = int(np.argmax(tpr - fpr))
    return float(min(thresholds[best], 1.0))


def false_alarm_threshold(y: np.ndarray, proba: np.ndarray, max_fpr: float) -> float:
    """Lowest threshold whose false-positive rate stays within ``max_fpr`` (an alarm budget:
    the early-warning level flags at most that share of periods that did not fail)."""
    if len(np.unique(y)) < 2:
        return 0.5
    fpr, _, thresholds = roc_curve(y, proba)
    idx = int(np.flatnonzero(fpr <= max_fpr)[-1])
    return float(min(thresholds[idx], 1.0))


def classification_metrics(y: np.ndarray, proba: np.ndarray, threshold: float) -> dict[str, Any]:
    pred = (proba >= threshold).astype(int)
    both = len(np.unique(y)) == 2
    return {
        "precision": _r(precision_score(y, pred, zero_division=0)),
        "recall": _r(recall_score(y, pred, zero_division=0)),
        "f1": _r(f1_score(y, pred, zero_division=0)),
        "roc_auc": _r(roc_auc_score(y, proba)) if both else None,
        "pr_auc": _r(average_precision_score(y, proba)) if both else None,
        "false_positive_rate": _r(float(np.mean(pred[y == 0]))) if (y == 0).any() else None,
        "threshold": _r(threshold),
        "positive_rate": _r(float(np.mean(y))),
        "n": len(y),
    }


def regression_score(metrics: dict[str, Any]) -> float:
    """Lower is better (selection on validation)."""
    return float(metrics["mae"])


def classification_score(metrics: dict[str, Any]) -> float:
    """Lower is better: negative ROC-AUC (independent of failure prevalence, which shifts
    between training data and deployment), PR-AUC as tie-break."""
    pr = metrics.get("pr_auc") or 0.0
    roc = metrics.get("roc_auc") or 0.0
    return -(float(roc) + 1e-3 * float(pr))
