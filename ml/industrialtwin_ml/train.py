"""Train, evaluate and save the predictive-maintenance bundle.

    python -m industrialtwin_ml.train --database-url postgresql+psycopg://... --out artifacts

Steps: load history from PostgreSQL -> label per machine life -> temporal split by life
(train / validation / test) -> regression tasks: fit every candidate on train, select on
validation, refit the winner on train+validation; failure risk: select the model and the
decision threshold by cross-validation grouped by life over train+validation (one validation
life per machine is too few and too skewed to calibrate a threshold) -> report test metrics
for every candidate and baseline -> save the bundle, metrics.json and MODEL_CARD.md.
"""

import argparse
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold
from sqlalchemy import create_engine

from industrialtwin_ml import __version__
from industrialtwin_ml.anomaly_train import build_anomaly_layer
from industrialtwin_ml.config import (
    FAILURE_HEALTH,
    FORECAST_HORIZONS_MIN,
    RISK_HORIZON_H,
    RUL_CAP_H,
    TRAIN_STRIDE_MIN,
    TREND_WINDOW_MIN,
)
from industrialtwin_ml.data import Limits, MachineHistory, load_histories
from industrialtwin_ml.dataset import LifeRows, Split, build_lives, split_by_life, stack
from industrialtwin_ml.evaluate import (
    best_threshold,
    classification_metrics,
    classification_score,
    false_alarm_threshold,
    regression_metrics,
    regression_score,
)
from industrialtwin_ml.features import FEATURE_COLUMNS, HIGH_LIMITED, validate_features
from industrialtwin_ml.minutes import AGGREGATION_SCHEMA
from industrialtwin_ml.models import (
    ALGORITHMS,
    classifier,
    library_versions,
    positive_proba,
    regressor,
)

logger = logging.getLogger("industrialtwin_ml.train")

BUNDLE_SCHEMA = 4  # 4 adds the anomaly / novelty / drift layer (M5)
# Bundles inference can still read (3 = M4 bundles, without the anomaly layer).
SUPPORTED_SCHEMAS = (3, 4)
BUNDLE_FILE = "bundle.joblib"
FORECAST_METRICS = {"forecast_temperature": "temperature_c", "forecast_vibration": "vibration_mm_s"}
UNITS = {"forecast_temperature": "°C", "forecast_vibration": "mm/s", "degradation": "", "rul": "h"}


@dataclass
class TaskData:
    X: pd.DataFrame
    y: np.ndarray
    machine_ids: np.ndarray
    persistence: np.ndarray | None = None  # baseline for forecasts: "no change"
    groups: np.ndarray | None = None  # life id per row (grouped cross-validation)


@dataclass
class TaskResult:
    name: str
    kind: str  # "regression" | "classification"
    columns: list[str]
    selected: str
    model: Any
    threshold: float | None
    interval: tuple[float, float] | None  # validation residual quantiles (10 %, 90 %)
    validation: dict[str, dict[str, Any]] = field(default_factory=dict)
    test: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Classification only: a lower "elevated risk" threshold and how it performs.
    early_warning: dict[str, Any] | None = None


def task_data(df: pd.DataFrame, task: str) -> TaskData:
    X = validate_features(df)
    ids = df["machine_id"].to_numpy()
    if task in FORECAST_METRICS:
        metric = FORECAST_METRICS[task]
        parts, ys, mids, persist = [], [], [], []
        for h in FORECAST_HORIZONS_MIN:
            y = df[f"{task}_{h}"]
            ok = y.notna().to_numpy()
            Xh = X[ok].copy()
            Xh["horizon_min"] = float(h)
            parts.append(Xh)
            ys.append(y[ok].to_numpy())
            mids.append(ids[ok])
            persist.append(X[f"{metric}__last"].to_numpy()[ok])
        return TaskData(
            pd.concat(parts), np.concatenate(ys), np.concatenate(mids), np.concatenate(persist)
        )
    column = {"failure_risk": "failure_risk", "degradation": "degradation", "rul": "rul"}[task]
    ok = df[column].notna().to_numpy()
    groups = df["life_id"].astype(str).to_numpy()[ok] if "life_id" in df else None
    return TaskData(X[ok], df[column].to_numpy()[ok], ids[ok], groups=groups)


def _scale(task: str, machine_ids: np.ndarray, limits: dict[str, Limits]) -> np.ndarray | None:
    """Per-row factor converting normalised forecast errors to physical units."""
    if task not in FORECAST_METRICS:
        return None
    metric = FORECAST_METRICS[task]
    assert metric in HIGH_LIMITED
    factors = {}
    for mid, lim in limits.items():
        warn, alarm = lim.get(metric, {}).get("warn_high"), lim.get(metric, {}).get("alarm_high")
        factors[mid] = 3 * (alarm - warn) if warn is not None and alarm is not None else np.nan
    return np.array([factors.get(m, np.nan) for m in machine_ids], dtype=float)


def _fit_eval_regression(
    task: str,
    train: TaskData,
    val: TaskData,
    test: TaskData,
    limits: dict[str, Limits],
    algorithms: tuple[str, ...],
    seed: int,
) -> TaskResult:
    result = TaskResult(task, "regression", list(train.X.columns), "", None, None, None)
    names = [*algorithms, "baseline_mean", "baseline_ridge"]
    fitted: dict[str, Any] = {}
    for name in names:
        started = time.perf_counter()
        model = regressor(name, seed).fit(train.X, train.y)
        fitted[name] = model
        result.validation[name] = regression_metrics(
            val.y, model.predict(val.X), _scale(task, val.machine_ids, limits)
        )
        result.test[name] = regression_metrics(
            test.y, model.predict(test.X), _scale(task, test.machine_ids, limits)
        )
        result.test[name]["fit_seconds"] = round(time.perf_counter() - started, 1)
    if (
        train.persistence is not None
        and test.persistence is not None
        and val.persistence is not None
    ):
        # "Value stays where it is." Where the last reading is missing (sensor/comm gap
        # longer than the forward-fill limit) the baseline falls back to the training mean.
        fallback = float(np.mean(train.y))
        for split_name, part in (("validation", val), ("test", test)):
            assert part.persistence is not None
            gap = ~np.isfinite(part.persistence)
            pred = np.where(gap, fallback, part.persistence)
            metrics = regression_metrics(part.y, pred, _scale(task, part.machine_ids, limits))
            metrics["fallback_rows"] = int(gap.sum())
            getattr(result, split_name)["baseline_persistence"] = metrics
    result.selected = min(algorithms, key=lambda n: regression_score(result.validation[n]))
    residuals = val.y - fitted[result.selected].predict(val.X)
    result.interval = (float(np.quantile(residuals, 0.1)), float(np.quantile(residuals, 0.9)))
    final = regressor(result.selected, seed).fit(
        pd.concat([train.X, val.X]), np.concatenate([train.y, val.y])
    )
    result.model = final
    result.test["selected"] = {
        "algorithm": result.selected,
        **regression_metrics(test.y, final.predict(test.X), _scale(task, test.machine_ids, limits)),
    }
    return result


CV_FOLDS = 5
EARLY_WARNING_MAX_FPR = 0.2  # elevated-risk alarm budget (share of non-failing periods)


def _fit_eval_classification(
    task: str,
    train: TaskData,
    val: TaskData,
    test: TaskData,
    algorithms: tuple[str, ...],
    seed: int,
) -> TaskResult:
    """Select model and threshold on out-of-fold predictions over train+validation lives
    (folds never split a life); refit every candidate on all of it; evaluate on test."""
    result = TaskResult(task, "classification", list(train.X.columns), "", None, None, None)
    X = pd.concat([train.X, val.X])
    y = np.concatenate([train.y, val.y]).astype(int)
    assert train.groups is not None and val.groups is not None
    groups = np.concatenate([train.groups, val.groups])
    if len(np.unique(y)) < 2:
        raise SystemExit(f"{task}: train+validation lives contain only one class")
    folds = list(GroupKFold(n_splits=min(CV_FOLDS, len(set(groups)))).split(X, y, groups))
    thresholds: dict[str, float] = {}
    oofs: dict[str, np.ndarray] = {}
    test_scores: dict[str, np.ndarray] = {}
    for name in [*algorithms, "baseline_prior", "baseline_logistic"]:
        oof = np.zeros(len(y))
        for fit_idx, eval_idx in folds:
            rate = float(np.mean(y[fit_idx]))
            if rate in (0.0, 1.0):  # fold saw one class only: it can only predict that class
                oof[eval_idx] = rate
                continue
            model = classifier(name, seed, rate).fit(X.iloc[fit_idx], y[fit_idx])
            oof[eval_idx] = positive_proba(model, X.iloc[eval_idx])
        thresholds[name] = best_threshold(y, oof)
        result.validation[name] = classification_metrics(y, oof, thresholds[name])
        final = classifier(name, seed, float(np.mean(y))).fit(X, y)
        oofs[name], test_scores[name] = oof, positive_proba(final, test.X)
        result.test[name] = classification_metrics(test.y, test_scores[name], thresholds[name])
        if name in algorithms:
            result.validation[name]["cv_folds"] = len(folds)
            if result.model is None or classification_score(
                result.validation[name]
            ) < classification_score(result.validation[result.selected]):
                result.selected, result.model = name, final
    result.threshold = thresholds[result.selected]
    result.test["selected"] = {"algorithm": result.selected, **result.test[result.selected]}
    # Scores are not calibrated probabilities, so "elevated" is not a fixed fraction of the
    # threshold: it is the lowest score whose out-of-fold false-alarm rate fits the budget.
    oof, scores = oofs[result.selected], test_scores[result.selected]
    early = min(false_alarm_threshold(y, oof, EARLY_WARNING_MAX_FPR), result.threshold)
    result.early_warning = {
        "threshold": early,
        "max_false_positive_rate": EARLY_WARNING_MAX_FPR,
        "cv": classification_metrics(y, oof, early),
        "test": classification_metrics(test.y, scores, early),
    }
    return result


def describe_dataset(
    lives: list[LifeRows], split: Split, histories: list[MachineHistory]
) -> dict[str, Any]:
    def part(ls: list[LifeRows]) -> dict[str, Any]:
        return {
            "lives": len(ls),
            "failed_lives": sum(life.failed for life in ls),
            "minutes": int(sum(len(life.frame) for life in ls)),
        }

    readings = int(sum(len(h.readings) for h in histories))
    first = min((h.readings.index.min() for h in histories if len(h.readings)), default=None)
    last = max((h.readings.index.max() for h in histories if len(h.readings)), default=None)
    fingerprint = hashlib.sha256(
        json.dumps(sorted((life.life_id, len(life.frame)) for life in lives)).encode()
    ).hexdigest()[:16]
    return {
        "source": "PostgreSQL machine_readings (simulator-generated, synthetic)",
        "machines": len(histories),
        "readings": readings,
        "time_range": [str(first), str(last)],
        "lives_total": len(lives),
        "train": part(split.train),
        "validation": part(split.validation),
        "test": part(split.test),
        "test_life_ids": sorted(life.life_id for life in split.test),
        "fingerprint": fingerprint,
    }


def train(
    histories: list[MachineHistory],
    *,
    algorithms: tuple[str, ...] = ALGORITHMS,
    seed: int = 42,
    stride: int = TRAIN_STRIDE_MIN,
    anomaly: bool = True,
) -> dict[str, Any]:
    np.random.seed(seed)
    lives = build_lives(histories)
    split = split_by_life(lives)
    if not split.train or not split.validation or not split.test:
        raise SystemExit(
            "not enough labelled history: need >= 4 lives per machine for train, validation "
            "and test (run the historian first)"
        )
    frames = {k: stack(getattr(split, k), stride) for k in ("train", "validation", "test")}
    limits = {h.machine_id: h.limits for h in histories}

    results: dict[str, TaskResult] = {}
    for task in ("forecast_temperature", "forecast_vibration", "degradation", "rul"):
        tr, va, te = (task_data(frames[k], task) for k in ("train", "validation", "test"))
        if min(len(tr.y), len(va.y), len(te.y)) < 20:
            logger.warning("skipping %s: too few labelled rows", task)
            continue
        logger.info("training %s on %d rows", task, len(tr.y))
        results[task] = _fit_eval_regression(task, tr, va, te, limits, algorithms, seed)
    tr, va, te = (task_data(frames[k], "failure_risk") for k in ("train", "validation", "test"))
    logger.info("training failure_risk on %d rows", len(tr.y))
    results["failure_risk"] = _fit_eval_classification("failure_risk", tr, va, te, algorithms, seed)

    X_train = validate_features(frames["train"])
    ranges = {
        c: (float(np.nanpercentile(X_train[c], 1)), float(np.nanpercentile(X_train[c], 99)))
        for c in FEATURE_COLUMNS
        if X_train[c].notna().any()
    }
    bundle: dict[str, Any] = {
        "schema": BUNDLE_SCHEMA,
        "version": datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"),
        "created_at": datetime.now(UTC).isoformat(),
        "package_version": __version__,
        "seed": seed,
        "stride_min": stride,
        "config": {
            "failure_health": FAILURE_HEALTH,
            "risk_horizon_h": RISK_HORIZON_H,
            "rul_cap_h": RUL_CAP_H,
            "forecast_horizons_min": list(FORECAST_HORIZONS_MIN),
            # Raw history inference must be given for the features to match training.
            "history_min": TREND_WINDOW_MIN,
            # What one input row is (minutes.py): inference refuses other definitions.
            "input": {
                "resolution": "1min",
                "value": "last reading of each complete minute",
                "aggregation_schema": AGGREGATION_SCHEMA,
            },
        },
        "feature_columns": FEATURE_COLUMNS,
        "feature_ranges": ranges,
        "dataset": describe_dataset(lives, split, histories),
        "libraries": library_versions(),
        "tasks": {
            name: {
                "kind": r.kind,
                "columns": r.columns,
                "selected": r.selected,
                "model": r.model,
                "threshold": r.threshold,
                "early_warning": r.early_warning,
                "interval": r.interval,
                "validation": r.validation,
                "test": r.test,
            }
            for name, r in results.items()
        },
    }
    if anomaly:
        logger.info("training the anomaly / novelty / drift layer")
        bundle["anomaly"] = build_anomaly_layer(histories, lives, split, seed=seed)
    return bundle


def metrics_view(bundle: dict[str, Any]) -> dict[str, Any]:
    """The bundle without fitted models (JSON-serialisable)."""
    view = {k: v for k, v in bundle.items() if k not in ("tasks", "feature_ranges", "anomaly")}
    view["tasks"] = {
        name: {k: v for k, v in t.items() if k != "model"} for name, t in bundle["tasks"].items()
    }
    if "anomaly" in bundle:
        view["anomaly"] = {
            "schema": bundle["anomaly"]["schema"],
            "machine_types": sorted(bundle["anomaly"]["models"]),
            "evaluation": bundle["anomaly"]["evaluation"],
        }
    return view


def _fmt(v: Any) -> str:
    return "—" if v is None else f"{v:g}" if isinstance(v, float) else str(v)


def model_card(bundle: dict[str, Any]) -> str:
    ds = bundle["dataset"]
    lines = [
        f"# Model card — bundle {bundle['version']}",
        "",
        "> **Synthetic-data evaluation.** Every number below comes from a held-out split of",
        "> simulator-generated history. It shows the pipeline works and how models compare on",
        "> this simulator; it is **not** evidence of accuracy on real industrial equipment.",
        "",
        "## Dataset",
        "",
        f"- Source: {ds['source']}",
        f"- {ds['machines']} machines, {ds['readings']:,} readings, "
        f"{ds['time_range'][0]} → {ds['time_range'][1]}",
        f"- Machine lives: {ds['lives_total']} (train {ds['train']['lives']} / validation "
        f"{ds['validation']['lives']} / test {ds['test']['lives']}); failed lives: train "
        f"{ds['train']['failed_lives']}, validation {ds['validation']['failed_lives']}, test "
        f"{ds['test']['failed_lives']}",
        f"- Split: temporal, by whole life per machine (no life in two sets). "
        f"Training rows sampled every {bundle['stride_min']} min. Seed {bundle['seed']}.",
        f"- Data fingerprint: `{ds['fingerprint']}`",
        "",
        "## Results on the test lives",
        "",
    ]
    for name, task in bundle["tasks"].items():
        lines.append(f"### {name} — selected: `{task['selected']}`")
        lines.append("")
        if task["kind"] == "regression":
            unit = UNITS.get(name, "")
            lines.append(f"| model | MAE {unit} | RMSE {unit} | R² |")
            lines.append("|---|---|---|---|")
            for model, m in task["test"].items():
                if model == "selected":
                    continue
                lines.append(
                    f"| {model} | {_fmt(m['mae'])} | {_fmt(m['rmse'])} | {_fmt(m['r2'])} |"
                )
            s = task["test"]["selected"]
            lines.append(
                f"| **selected ({s['algorithm']}, refit on train+validation)** | "
                f"**{_fmt(s['mae'])}** | **{_fmt(s['rmse'])}** | **{_fmt(s['r2'])}** |"
            )
        else:
            lines.append("| model | precision | recall | F1 | ROC-AUC | PR-AUC |")
            lines.append("|---|---|---|---|---|---|")
            for model, m in task["test"].items():
                if model == "selected":
                    continue
                lines.append(
                    f"| {model} | {_fmt(m['precision'])} | {_fmt(m['recall'])} | {_fmt(m['f1'])} | "
                    f"{_fmt(m['roc_auc'])} | {_fmt(m['pr_auc'])} |"
                )
            s = task["test"]["selected"]
            lines.append(
                f"| **selected ({s['algorithm']})** | **{_fmt(s['precision'])}** | "
                f"**{_fmt(s['recall'])}** | **{_fmt(s['f1'])}** | **{_fmt(s['roc_auc'])}** | "
                f"**{_fmt(s['pr_auc'])}** |"
            )
            lines.append("")
            lines.append(
                f"Model and threshold {_fmt(s['threshold'])} chosen by {CV_FOLDS}-fold "
                "cross-validation grouped by life over train+validation (ROC-AUC; threshold "
                "maximises TPR - FPR); every "
                f"candidate refit on train+validation; test positive rate "
                f"{_fmt(s['positive_rate'])}."
            )
            ew = task.get("early_warning")
            if ew:
                lines.append("")
                lines.append(
                    f'Early-warning ("elevated") threshold {_fmt(ew["threshold"])}: the lowest '
                    f"score flagging at most {ew['max_false_positive_rate']:.0%} of non-failing "
                    "periods out of fold. On the test lives: precision "
                    f"{_fmt(ew['test']['precision'])}, recall {_fmt(ew['test']['recall'])}, "
                    f"false-positive rate {_fmt(ew['test']['false_positive_rate'])}. Scores are "
                    "ranking scores from class-weighted models, not calibrated probabilities."
                )
        lines.append("")
    lines += anomaly_card(bundle)
    lines += [
        "## Libraries",
        "",
        ", ".join(f"{k} {v}" for k, v in bundle["libraries"].items()),
        "",
    ]
    return "\n".join(lines)


def anomaly_card(bundle: dict[str, Any]) -> list[str]:
    """Model-card section for the anomaly layer (empty for M4 bundles)."""
    layer = bundle.get("anomaly")
    if not layer:
        return []
    ev = layer["evaluation"]
    det = ev["detection"]
    lines = [
        "## Anomaly detection (test lives)",
        "",
        f"Positive minutes: {ev['positive_definition']}. Normal minutes: no fault active "
        "now or in the previous 15 min and health >= 0.9.",
        "",
        "| method | false-positive rate (normal minutes) | faults detected (episodes) | "
        "median delay (min) |",
        "|---|---|---|---|",
    ]
    for method, r in det.items():
        faults = r["faults"]
        episodes = sum(f["episodes"] for f in faults.values())
        detected = sum(f["episodes"] * f["episode_detection_rate"] for f in faults.values())
        delays = [
            f["median_delay_min"] for f in faults.values() if f["median_delay_min"] is not None
        ]
        median_delay = float(np.median(delays)) if delays else None
        lines.append(
            f"| {method} | {_fmt(r['false_positive_rate'])} | "
            f"{round(detected)}/{episodes} | {_fmt(median_delay)} |"
        )
    ens = det.get("ensemble", {}).get("faults", {})
    if ens:
        lines += [
            "",
            "Ensemble (2 of 3 detectors) by fault:",
            "",
            "| fault | episodes | detected | minute recall | median delay (min) |",
            "|---|---|---|---|---|",
        ]
        for label, f in ens.items():
            lines.append(
                f"| {label} | {f['episodes']} | {_fmt(f['episode_detection_rate'])} | "
                f"{_fmt(f['minute_recall'])} | {_fmt(f['median_delay_min'])} |"
            )
    nov = ev.get("novelty_leave_one_fault_out") or {}
    if nov:
        lines += [
            "",
            "Known vs unseen (leave-one-fault-out on test anomalies):",
            "",
            "| fault | anomalous minutes | called known when in training | "
            "called unseen when held out |",
            "|---|---|---|---|",
        ]
        for label, r in nov.items():
            lines.append(
                f"| {label} | {r['anomalous_minutes']} | {_fmt(r['known_when_in_training'])} | "
                f"{_fmt(r['unseen_when_held_out'])} |"
            )
    lines += [
        "",
        f"Distribution guard (M4 features): {_fmt(ev['guard_outside_rate_on_test'])} of test rows "
        "flagged outside the training distribution.",
        "",
        "Sensor contributions are SHAP values of the Isolation Forest: association with the "
        "anomaly score, not causes.",
        "",
    ]
    return lines


def save(bundle: dict[str, Any], out: Path, set_latest: bool = True) -> Path:
    """Write the bundle; ``set_latest`` makes it the served model (False for candidates)."""
    target: Path = out / str(bundle["version"])
    target.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, target / BUNDLE_FILE, compress=3)
    (target / "metrics.json").write_text(json.dumps(metrics_view(bundle), indent=2, default=str))
    (target / "MODEL_CARD.md").write_text(model_card(bundle))
    if set_latest:
        latest = out / "LATEST"
        latest.write_text(bundle["version"] + "\n")
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--database-url", required=True, help="postgresql+psycopg://...")
    parser.add_argument("--out", type=Path, default=Path("artifacts"))
    parser.add_argument("--factory", default=None, help="Only this site code")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--stride", type=int, default=TRAIN_STRIDE_MIN)
    parser.add_argument(
        "--algorithms",
        default=",".join(ALGORITHMS),
        help="Comma-separated subset of " + ", ".join(ALGORITHMS),
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    url = args.database_url.replace("postgresql+asyncpg://", "postgresql+psycopg://")
    engine = create_engine(url)
    histories = load_histories(engine, args.factory)
    logger.info(
        "loaded %d machines, %d readings", len(histories), sum(len(h.readings) for h in histories)
    )
    algorithms = tuple(a for a in args.algorithms.split(",") if a)
    # Through the registry: the first model becomes champion; later ones are evaluated
    # candidates that are only served after an explicit, gated promotion.
    from industrialtwin_ml.adapt import train_and_register

    result = train_and_register(
        histories, args.out, seed=args.seed, algorithms=algorithms, stride=args.stride
    )
    target = args.out / result["version"]
    logger.info("saved bundle %s to %s (%s)", result["version"], target, result["action"])
    print((target / "MODEL_CARD.md").read_text())
    if result["action"] == "candidate":
        print(json.dumps({k: result[k] for k in ("passed", "gates")}, indent=2, default=str))
        print(
            "Candidate recorded, NOT served. Promote with: industrialtwin-models --models "
            f"{args.out} promote {result['version']} --reason '...'"
        )


if __name__ == "__main__":
    main()
