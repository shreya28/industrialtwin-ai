"""Fit and evaluate the anomaly / novelty / drift layer from the same lives as M4.

The split is M4's split (same life ids), so no test life of either layer was seen by the
other in training. Simulator ground truth (``sim_scenario``, ``sim_health``) selects the
normal training minutes and labels the evaluation; it is never a detector input.
"""

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from industrialtwin_ml.anomaly import (
    DETECTORS,
    LEVEL_WINDOW_MIN,
    SENSORS,
    InsufficientNormalDataError,
    NormalBehaviourModel,
)
from industrialtwin_ml.config import METRICS
from industrialtwin_ml.data import MachineHistory, scenario_per_minute, split_lives, to_minutely
from industrialtwin_ml.dataset import LifeRows, Split
from industrialtwin_ml.drift import Reference
from industrialtwin_ml.features import FEATURE_COLUMNS, HIGH_LIMITED, normalize
from industrialtwin_ml.novelty import DistributionGuard, FaultLibrary, classify

logger = logging.getLogger("industrialtwin_ml.anomaly_train")

ANOMALY_SCHEMA = 1
NORMAL_HEALTH = 0.9  # ground truth: minutes this healthy, with no fault active, are "normal"
FAULT_QUIET_MIN = 15  # ...and no fault in the previous 15 minutes (recovery is not normal)
# Faults whose effect is physical. Communication / sensor dropouts are data-quality events,
# handled by data completeness, and are reported separately.
PHYSICAL_FAULTS = ("overheating", "pressure_drop", "power_surge", "degradation", "bearing_wear")
GRADUAL_FAULTS = ("degradation", "bearing_wear")
GRADUAL_VISIBLE_HEALTH = 0.85  # gradual faults count as positives once health is below this
WEAR_PATTERN = "wear"  # label of stable, below-normal health in the fault library
MIN_TRAIN_NORMAL = 200  # normal minutes needed to fit a machine type's normal-behaviour model
MIN_VALIDATION_NORMAL = 60  # ...and to set its thresholds
STRIDE = 2  # minutes between evaluated rows for guard/drift (rows are autocorrelated)


PROFILE_COLUMNS = ("utilization_pct", "rpm", "power_kw")


def drift_inputs(model: NormalBehaviourModel, normalized: pd.DataFrame) -> pd.DataFrame:
    """Columns monitored for drift: each sensor's *load-conditioned residual* (reading minus
    normal at this load, so a different phase of the load cycle is not drift but a sensor
    offset is) and the raw operating profile (load, speed, power)."""
    residuals = model.inputs(normalized)[[f"{s}:residual" for s in SENSORS]]
    return residuals.join(normalized[list(PROFILE_COLUMNS)])


@dataclass
class LifeData:
    life_id: str
    machine_id: str
    machine_type: str
    normalized: pd.DataFrame
    scenario: pd.Series  # per minute, None = no fault
    health: pd.Series
    normal: pd.Series  # bool mask
    positive: pd.Series  # bool: physical fault visible (evaluation label)
    pattern: pd.Series  # known-pattern label for the fault library (None = not a pattern)


def life_data(histories: list[MachineHistory]) -> dict[str, LifeData]:
    out: dict[str, LifeData] = {}
    for h in histories:
        for i, life in enumerate(split_lives(h.readings)):
            if "sim_health" not in life or life["sim_health"].isna().all():
                continue
            minutely = to_minutely(life)
            if len(minutely) < 60:
                continue
            scenario = scenario_per_minute(life).reindex(minutely.index)
            health = minutely["sim_health"].ffill()
            faulted = scenario.notna().astype(float)
            recent_fault = faulted.rolling(FAULT_QUIET_MIN, min_periods=1).max() > 0
            normal = (health >= NORMAL_HEALTH) & ~recent_fault
            physical = scenario.isin(PHYSICAL_FAULTS)
            gradual = scenario.isin(GRADUAL_FAULTS)
            positive = physical & (~gradual | (health < GRADUAL_VISIBLE_HEALTH))
            # Stable wear (health below "normal", no fault active) is a known condition too:
            # without it every worn-but-steady machine would look like an unseen pattern.
            worn = (health < NORMAL_HEALTH) & scenario.isna() & ~recent_fault
            pattern = scenario.where(positive).astype(object)
            pattern[worn.fillna(False)] = WEAR_PATTERN
            out[f"{h.machine_id}#{i}"] = LifeData(
                life_id=f"{h.machine_id}#{i}",
                machine_id=h.machine_id,
                machine_type=h.machine_type,
                normalized=normalize(minutely, h.limits),
                scenario=scenario,
                health=health,
                normal=normal.fillna(False),
                positive=positive.fillna(False),
                pattern=pattern,
            )
    return out


def _rule_flags(normalized: pd.DataFrame) -> pd.Series:
    """Baseline: the existing limit rule (any smoothed sensor past its warning limit)."""
    level = normalized[list(METRICS)].rolling(LEVEL_WINDOW_MIN, min_periods=3).mean()
    flags = pd.Series(False, index=normalized.index)
    for m in METRICS:
        if m in HIGH_LIMITED:
            flags |= level[m] >= 2 / 3
        elif m in ("pressure_bar", "rpm"):
            flags |= (level[m] < 0) | (level[m] > 1)
    return flags


def _episodes(labels: pd.Series) -> list[tuple[str, pd.Timestamp, pd.Timestamp]]:
    """Contiguous runs of the same (non-null) label."""
    runs: list[tuple[str, pd.Timestamp, pd.Timestamp]] = []
    current: str | None = None
    start: pd.Timestamp | None = None
    prev: pd.Timestamp | None = None
    for t, v in labels.items():
        v = v if isinstance(v, str) else None
        if v != current:
            if current is not None and start is not None and prev is not None:
                runs.append((current, start, prev))
            current, start = v, t  # type: ignore[assignment]
        prev = t  # type: ignore[assignment]
    if current is not None and start is not None and prev is not None:
        runs.append((current, start, prev))
    return runs


def _evaluate(
    lives: list[LifeData], flags_by_life: dict[str, dict[str, pd.Series]]
) -> dict[str, Any]:
    """False-positive rate on normal minutes; per fault: minute recall, episode detection
    rate and median delay — for each method (detectors, ensemble, limit-rule baseline)."""
    methods = next(iter(flags_by_life.values())).keys() if flags_by_life else []
    result: dict[str, Any] = {}
    for method in methods:
        normal_n = normal_fp = 0
        per_fault: dict[str, dict[str, list[float]]] = {}
        for life in lives:
            if life.life_id not in flags_by_life:  # its machine type has no model (too little data)
                continue
            flags = flags_by_life[life.life_id][method].reindex(life.normalized.index).fillna(False)
            normal_n += int(life.normal.sum())
            normal_fp += int((flags & life.normal).sum())
            for label, start, end in _episodes(life.scenario.where(life.positive)):
                stats = per_fault.setdefault(label, {"minutes": [], "detected": [], "delay": []})
                window = flags.loc[start:end]
                stats["minutes"].append(float(window.mean()))
                hit = window[window]
                stats["detected"].append(1.0 if len(hit) else 0.0)
                if len(hit):
                    stats["delay"].append((hit.index[0] - start).total_seconds() / 60)
        result[method] = {
            "false_positive_rate": round(normal_fp / normal_n, 4) if normal_n else None,
            "normal_minutes": normal_n,
            "faults": {
                label: {
                    "episodes": len(s["detected"]),
                    "episode_detection_rate": round(float(np.mean(s["detected"])), 3),
                    "minute_recall": round(float(np.mean(s["minutes"])), 3),
                    "median_delay_min": round(float(np.median(s["delay"])), 1)
                    if s["delay"]
                    else None,
                }
                for label, s in sorted(per_fault.items())
            },
        }
    return result


def build_anomaly_layer(
    histories: list[MachineHistory],
    lives: list[LifeRows],
    split: Split,
    seed: int = 42,
) -> dict[str, Any]:
    data = life_data(histories)
    ids = {k: {lf.life_id for lf in getattr(split, k)} for k in ("train", "validation", "test")}
    parts = {k: [data[i] for i in ids[k] if i in data] for k in ids}

    # --- normal-behaviour models, one per machine type -------------------------------------
    models: dict[str, NormalBehaviourModel] = {}
    skipped: list[str] = []
    libraries: dict[str, FaultLibrary | None] = {}
    flags_by_life: dict[str, dict[str, pd.Series]] = {}
    novelty_eval: dict[str, dict[str, float]] = {}
    for mtype in sorted({d.machine_type for d in data.values()}):
        tr = [d for d in parts["train"] if d.machine_type == mtype]
        va = [d for d in parts["validation"] if d.machine_type == mtype]
        te = [d for d in parts["test"] if d.machine_type == mtype]
        # Validation sets the alert thresholds, so it needs normal minutes too: a validation
        # life can exist yet hold none (e.g. a degrading fragment split off by a data gap).
        if (
            sum(int(d.normal.sum()) for d in tr) < MIN_TRAIN_NORMAL
            or sum(int(d.normal.sum()) for d in va) < MIN_VALIDATION_NORMAL
        ):
            logger.warning("anomaly: skipping %s (too little normal data)", mtype)
            skipped.append(mtype)
            continue
        logger.info("anomaly: fitting normal behaviour for %s", mtype)
        try:
            model = NormalBehaviourModel(mtype, seed=seed).fit(
                [(d.normalized, d.normal) for d in tr], [(d.normalized, d.normal) for d in va]
            )
        except InsufficientNormalDataError as exc:
            logger.warning("anomaly: skipping %s (%s)", mtype, exc)
            skipped.append(mtype)
            continue
        models[mtype] = model

        # Known fault patterns: detected fault minutes of the training lives.
        pts, labels = [], []
        for d in tr:
            X = model.inputs(d.normalized)
            ok = X.notna().any(axis=1) & d.pattern.notna()
            if not ok.any():
                continue
            _, _, code = model.severity(model.detector_scores(X[ok]))
            Z = model._matrix(X[ok])[code > 0]
            pts.append(Z)
            labels += [str(s) for s in d.pattern[ok][code > 0]]
        library = FaultLibrary.build(np.vstack(pts), labels) if pts else None
        libraries[mtype] = library

        # Test-life flags per method.
        for d in te:
            X = model.inputs(d.normalized)
            ok = X.notna().any(axis=1)
            scores = model.detector_scores(X[ok])
            _, _, code = model.severity(scores)
            flags = {
                name: pd.Series(scores[name] > model.thresholds[name][0], index=X.index[ok])
                for name in DETECTORS
            }
            flags["ensemble"] = pd.Series(code > 0, index=X.index[ok])
            flags["limit_rule_baseline"] = _rule_flags(d.normalized)
            flags_by_life[d.life_id] = flags

        # Leave-one-fault-out: is a fault type called "unseen" when it was never in training?
        if library is not None:
            for held_out in sorted(set(labels)):
                keep = [i for i, lab in enumerate(labels) if lab != held_out]
                reduced = FaultLibrary.build(
                    np.vstack(pts)[keep] if keep else np.empty((0, 10)),
                    [labels[i] for i in keep],
                )
                stats = novelty_eval.setdefault(held_out, {"known": 0, "unseen": 0, "n": 0})
                for d in te:
                    X = model.inputs(d.normalized)
                    rows = X.notna().any(axis=1) & (d.pattern == held_out)
                    if not rows.any():
                        continue
                    _, _, code = model.severity(model.detector_scores(X[rows]))
                    for z in model._matrix(X[rows])[code > 0]:
                        stats["n"] += 1
                        for lib, key in ((library, "known"), (reduced, "unseen")):
                            if lib is None:
                                if key == "unseen":
                                    stats[key] += 1
                                continue
                            dist, radius, _ = lib.nearest(z)
                            status = "unseen" if dist > radius else "known"
                            if status == key:
                                stats[key] += 1

    evaluation = _evaluate(parts["test"], flags_by_life)

    # --- distribution guard on the M4 feature space ----------------------------------------
    def stacked(lifes: list[LifeRows]) -> pd.DataFrame:
        return pd.concat([lf.frame.iloc[::STRIDE] for lf in lifes]) if lifes else pd.DataFrame()

    guard_train, guard_val, guard_test = (
        stacked(split.train),
        stacked(split.validation),
        stacked(split.test),
    )
    guard = DistributionGuard(columns=list(FEATURE_COLUMNS), seed=seed).fit(guard_train, guard_val)
    test_scores = guard.scores(guard_test) if len(guard_test) else {}
    guard_rate = (
        float(np.mean(np.any([test_scores[k] > guard.thresholds[k] for k in test_scores], axis=0)))
        if test_scores
        else None
    )

    # --- drift references ---------------------------------------------------------------------
    # Like for like: each machine's *normal operation* in its own training lives (machine type
    # as a fallback for machines not in training). Normal minutes only: wear and faults are
    # what the detectors and predictions are for; drift means normal behaviour itself changed
    # (sensor shift, recalibration, a different operating profile). A fleet-pooled or
    # all-rows reference made healthy machines look drifted (PSI > 3) in testing.
    drift_machines: dict[str, dict[str, Reference]] = {}
    drift_types: dict[str, dict[str, Reference]] = {}
    train_lives = parts["train"]

    def references(lifes: list[LifeData]) -> dict[str, Reference]:
        model = models.get(lifes[0].machine_type)
        if model is None:
            return {}
        rows = pd.concat([drift_inputs(model, d.normalized)[d.normal] for d in lifes]).iloc[
            ::STRIDE
        ]
        refs = {c: Reference.fit(rows[c], seed=seed) for c in rows.columns}
        return {c: r for c, r in refs.items() if r is not None}

    for machine_id in sorted({d.machine_id for d in train_lives}):
        drift_machines[machine_id] = references(
            [d for d in train_lives if d.machine_id == machine_id]
        )
    for mtype in sorted({d.machine_type for d in train_lives}):
        drift_types[mtype] = references([d for d in train_lives if d.machine_type == mtype])

    return {
        "schema": ANOMALY_SCHEMA,
        "models": models,
        "libraries": libraries,
        "guard": guard,
        "drift": {"machines": drift_machines, "types": drift_types},
        "evaluation": {
            "detection": evaluation,
            "novelty_leave_one_fault_out": {
                k: {
                    "anomalous_minutes": int(v["n"]),
                    "known_when_in_training": round(v["known"] / v["n"], 3) if v["n"] else None,
                    "unseen_when_held_out": round(v["unseen"] / v["n"], 3) if v["n"] else None,
                }
                for k, v in sorted(novelty_eval.items())
            },
            "guard_outside_rate_on_test": None if guard_rate is None else round(guard_rate, 4),
            "thresholds": {
                t: {d: [round(x, 4) for x in m.thresholds[d]] for d in DETECTORS}
                for t, m in models.items()
            },
            "normal_minutes": {
                t: {"train": m.n_train, "validation": m.n_validation} for t, m in models.items()
            },
            # Machine types without enough normal data get no anomaly model: their machines
            # are assessed as "uncertain" and their test lives are not in the evaluation.
            "skipped_machine_types": skipped,
            "positive_definition": (
                "physical fault active (overheating, pressure drop, power surge), or gradual "
                f"fault (degradation, bearing wear) once health < {GRADUAL_VISIBLE_HEALTH}"
            ),
        },
    }


__all__ = ["build_anomaly_layer", "classify", "life_data"]
