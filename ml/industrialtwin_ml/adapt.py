"""Adaptive learning: validate new data, train a candidate, compare it with the champion on
data neither model has seen, and promote or roll back only on explicit request.

    industrialtwin-models status
    industrialtwin-models candidate --database-url ... [--trigger "drift: ..."]
    industrialtwin-models promote <version> --reason "..."
    industrialtwin-models rollback --reason "..."

Nothing here deploys a model by itself: ``candidate`` records an evaluated candidate,
``promote`` serves it only if every predefined gate passed.
"""

import argparse
import json
import logging
from pathlib import Path
from typing import Any

import joblib
import pandas as pd
from sqlalchemy import create_engine

from industrialtwin_ml import registry
from industrialtwin_ml.anomaly_train import life_data
from industrialtwin_ml.config import TRAIN_STRIDE_MIN
from industrialtwin_ml.data import MachineHistory, load_histories
from industrialtwin_ml.dataset import LifeRows, build_lives, stack
from industrialtwin_ml.evaluate import classification_metrics, regression_metrics
from industrialtwin_ml.features import FeatureValidationError, validate_features
from industrialtwin_ml.models import positive_proba
from industrialtwin_ml.train import BUNDLE_FILE, _scale, save, task_data, train

logger = logging.getLogger("industrialtwin_ml.adapt")

# --- predefined evaluation requirements (all must pass for a candidate to be promotable) ---
MAX_ERROR_INCREASE = 0.05  # candidate MAE may be at most 5 % worse than the champion's
MAX_ROC_AUC_DROP = 0.02
MIN_ROC_AUC = 0.70
MAX_ANOMALY_FALSE_POSITIVE_RATE = 0.02
MIN_EVALUATION_LIVES = 3
MIN_EVALUATION_FAILED_LIVES = 1
MAX_MISSING_SHARE = 0.3
REGRESSION_TASKS = ("forecast_temperature", "forecast_vibration", "degradation", "rul")


def _data_end(bundle: dict[str, Any]) -> pd.Timestamp:
    """End of the data a bundle was trained on, as a UTC timestamp."""
    end = pd.Timestamp(bundle["dataset"]["time_range"][1])
    utc: pd.Timestamp = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
    return utc


def _gate(name: str, passed: bool, detail: str) -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def validate_new_data(
    histories: list[MachineHistory], lives: list[LifeRows], champion: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Checks on the data before a candidate is trained from it."""
    checks = []
    per_machine: dict[str, int] = {}
    for lf in lives:
        per_machine[lf.machine_id] = per_machine.get(lf.machine_id, 0) + 1
    enough = [m for m, n in per_machine.items() if n >= 3]
    checks.append(
        _gate(
            "enough_lives",
            len(enough) >= max(1, len(histories) // 2),
            f"{len(enough)} of {len(histories)} machines have >= 3 labelled lives",
        )
    )
    try:
        frame = stack(lives, TRAIN_STRIDE_MIN)
        validate_features(frame)
        checks.append(_gate("features_valid", True, f"{len(frame)} rows passed feature validation"))
    except (FeatureValidationError, ValueError) as exc:
        checks.append(_gate("features_valid", False, str(exc)))
        frame = pd.DataFrame()
    if len(frame):
        missing_cols = [c for c in frame.columns if c.endswith("__missing60")]
        share = float(frame[missing_cols].mean().mean()) if missing_cols else 0.0
        checks.append(
            _gate(
                "data_completeness",
                share <= MAX_MISSING_SHARE,
                f"mean missing share {share:.3f} (max {MAX_MISSING_SHARE})",
            )
        )
    if champion is not None:
        end = _data_end(champion)
        newest = max((h.readings.index.max() for h in histories if len(h.readings)), default=None)
        checks.append(
            _gate(
                "new_data_since_champion",
                newest is not None and newest > end,
                f"newest reading {newest}, champion data ends {end}",
            )
        )
    return checks


def evaluation_lives(
    candidate: dict[str, Any], lives: list[LifeRows], champion: dict[str, Any]
) -> list[LifeRows]:
    """Candidate test lives that started after the champion's data ended: unseen by both."""
    end = _data_end(champion)
    test_ids = set(candidate["dataset"].get("test_life_ids", []))
    return [lf for lf in lives if lf.life_id in test_ids and lf.start > end]


def evaluate_on(
    bundle: dict[str, Any], lives: list[LifeRows], histories: list[MachineHistory]
) -> dict[str, Any]:
    """Primary metric per task for ``bundle`` on ``lives`` (selected model, stored threshold)."""
    frame = stack(lives, TRAIN_STRIDE_MIN)
    limits = {h.machine_id: h.limits for h in histories}
    out: dict[str, Any] = {}
    for task in REGRESSION_TASKS:
        if task not in bundle["tasks"]:
            continue
        data = task_data(frame, task)
        if len(data.y) < 20:
            continue
        spec = bundle["tasks"][task]
        pred = spec["model"].predict(data.X[spec["columns"]])
        out[task] = regression_metrics(data.y, pred, _scale(task, data.machine_ids, limits))
    data = task_data(frame, "failure_risk")
    if len(data.y) >= 20:
        spec = bundle["tasks"]["failure_risk"]
        proba = positive_proba(spec["model"], data.X[spec["columns"]])
        out["failure_risk"] = classification_metrics(data.y, proba, spec["threshold"])
    layer = bundle.get("anomaly")
    if layer:
        flagged = normal = 0
        data_by_life = life_data(histories)
        for lf in lives:
            d = data_by_life.get(lf.life_id)
            model = layer["models"].get(d.machine_type) if d else None
            if d is None or model is None:
                continue
            X = model.inputs(d.normalized)
            rows = X.notna().any(axis=1) & d.normal
            if rows.any():
                _, _, code = model.severity(model.detector_scores(X[rows]))
                flagged += int((code > 0).sum())
                normal += int(rows.sum())
        if normal:
            out["anomaly"] = {
                "false_positive_rate": round(flagged / normal, 4),
                "normal_minutes": normal,
            }
    return out


def compare(
    champion: dict[str, Any],
    candidate: dict[str, Any],
    lives: list[LifeRows],
    histories: list[MachineHistory],
    data_checks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Champion/challenger report with every gate and an overall ``passed``."""
    gates = list(data_checks)
    held = evaluation_lives(candidate, lives, champion)
    failed = sum(lf.failed for lf in held)
    enough = len(held) >= MIN_EVALUATION_LIVES and failed >= MIN_EVALUATION_FAILED_LIVES
    gates.append(
        _gate(
            "enough_new_evidence",
            enough,
            f"{len(held)} lives ({failed} failed) unseen by both models; need "
            f">= {MIN_EVALUATION_LIVES} with >= {MIN_EVALUATION_FAILED_LIVES} failed",
        )
    )
    champ = evaluate_on(champion, held, histories) if held else {}
    cand = evaluate_on(candidate, held, histories) if held else {}
    for task in REGRESSION_TASKS:
        if task in cand and task in champ:
            c, h = cand[task]["mae"], champ[task]["mae"]
            gates.append(
                _gate(
                    f"no_regression_{task}",
                    c <= h * (1 + MAX_ERROR_INCREASE),
                    f"MAE candidate {c:g} vs champion {h:g} (max +{MAX_ERROR_INCREASE:.0%})",
                )
            )
    if "failure_risk" in cand and "failure_risk" in champ:
        c, h = cand["failure_risk"]["roc_auc"], champ["failure_risk"]["roc_auc"]
        ok = c is not None and h is not None and c >= h - MAX_ROC_AUC_DROP and c >= MIN_ROC_AUC
        gates.append(
            _gate(
                "failure_risk_ranking",
                ok,
                f"ROC-AUC candidate {c} vs champion {h} (max drop {MAX_ROC_AUC_DROP}, "
                f"min {MIN_ROC_AUC})",
            )
        )
    for task in ("forecast_temperature", "forecast_vibration", "degradation"):
        test = candidate["tasks"].get(task, {}).get("test", {})
        if "selected" in test and "baseline_mean" in test:
            s, b = test["selected"]["mae"], test["baseline_mean"]["mae"]
            gates.append(
                _gate(f"beats_baseline_{task}", s < b, f"test MAE {s:g} vs mean baseline {b:g}")
            )
    if "anomaly" in cand:
        fpr = cand["anomaly"]["false_positive_rate"]
        gates.append(
            _gate(
                "anomaly_false_alarms",
                fpr <= MAX_ANOMALY_FALSE_POSITIVE_RATE,
                f"{fpr:.2%} of normal minutes flagged (max {MAX_ANOMALY_FALSE_POSITIVE_RATE:.0%})",
            )
        )
    return {
        "passed": all(g["passed"] for g in gates),
        "gates": gates,
        "evaluation_set": {
            "lives": len(held),
            "failed_lives": failed,
            "life_ids": sorted(lf.life_id for lf in held),
        },
        "champion": {"version": champion["version"], "metrics": champ},
        "candidate": {"version": candidate["version"], "metrics": cand},
        "note": "Synthetic simulator data. Passing gates means 'no worse on new simulated "
        "lives', not validated on real equipment.",
    }


def train_and_register(
    histories: list[MachineHistory],
    model_dir: Path,
    *,
    seed: int = 42,
    trigger: str = "manual",
    **train_kwargs: Any,
) -> dict[str, Any]:
    """Train on ``histories``. With no champion the model becomes the first champion;
    otherwise it is evaluated as a candidate and recorded (never served automatically)."""
    model_dir.mkdir(parents=True, exist_ok=True)
    reg = registry.load(model_dir)
    lives = build_lives(histories)
    champion = None
    if reg["champion"]:
        champion = joblib.load(model_dir / reg["champion"] / BUNDLE_FILE)
    data_checks = validate_new_data(histories, lives, champion)
    bundle = train(histories, seed=seed, **train_kwargs)
    save(bundle, model_dir, set_latest=False)
    if champion is None:
        registry.register_initial(model_dir, bundle["version"], "initial model (no champion)")
        return {"action": "initial", "version": bundle["version"], "data_checks": data_checks}
    report = compare(champion, bundle, lives, histories, data_checks)
    report["trigger"] = trigger
    registry.register_candidate(model_dir, bundle["version"], report)
    return {"action": "candidate", "version": bundle["version"], **report}


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(description="Model versions: candidates, promotion, rollback")
    parser.add_argument("--models", type=Path, default=Path("artifacts"), help="MODEL_DIR")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="champion, versions and history")
    cand = sub.add_parser("candidate", help="train and evaluate a candidate (never served)")
    cand.add_argument("--database-url", required=True)
    cand.add_argument("--factory", default=None)
    cand.add_argument("--seed", type=int, default=42)
    cand.add_argument("--trigger", default="manual", help="why (e.g. a drift event id)")
    prom = sub.add_parser("promote", help="serve a candidate that passed every gate")
    prom.add_argument("version")
    prom.add_argument("--reason", required=True)
    rb = sub.add_parser("rollback", help="return to the previous champion")
    rb.add_argument("--reason", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        if args.command == "status":
            _print(registry.load(args.models))
        elif args.command == "candidate":
            url = args.database_url.replace("postgresql+asyncpg://", "postgresql+psycopg://")
            histories = load_histories(create_engine(url), args.factory)
            _print(train_and_register(histories, args.models, seed=args.seed, trigger=args.trigger))
        elif args.command == "promote":
            _print(registry.promote(args.models, args.version, args.reason)["history"][-1])
        elif args.command == "rollback":
            _print(registry.rollback(args.models, args.reason)["history"][-1])
    except registry.RegistryError as exc:
        raise SystemExit(f"refused: {exc}") from exc


if __name__ == "__main__":
    main()


__all__ = ["compare", "evaluate_on", "train_and_register", "validate_new_data"]
