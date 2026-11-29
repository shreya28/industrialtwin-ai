"""Labelled training rows, built per machine life so nothing crosses a maintenance boundary.

Targets (all from the future of the same life; ground truth only from the simulator):
  forecast_temperature_h / forecast_vibration_h  normalised value h minutes ahead
  degradation                                    1 - ground-truth health (now)
  fails_within_24h                               health reaches FAILURE_HEALTH within 24 h
  rul_hours                                      hours until failure, capped at RUL_CAP_H
                                                 (only for lives that actually failed)

Ground truth (sim_health) is used for labels only and is never a feature.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from industrialtwin_ml.config import (
    FAILURE_HEALTH,
    FORECAST_HORIZONS_MIN,
    RISK_HORIZON_H,
    RUL_CAP_H,
    TRAIN_STRIDE_MIN,
)
from industrialtwin_ml.data import MachineHistory, split_lives, to_minutely
from industrialtwin_ml.features import build_features, normalize, usable

TASKS = ("forecast_temperature", "forecast_vibration", "degradation", "failure_risk", "rul")


@dataclass
class LifeRows:
    machine_id: str
    life_id: str
    start: pd.Timestamp
    failed: bool
    frame: pd.DataFrame  # features + targets for this life


def life_rows(history: MachineHistory, life: pd.DataFrame, index: int) -> LifeRows | None:
    minutely = to_minutely(life)
    if len(minutely) < 60:
        return None
    norm = normalize(minutely, history.limits)
    feats = build_features(norm, history.machine_type)

    health = minutely["sim_health"].ffill()
    failed_at = health.index[health <= FAILURE_HEALTH]
    failure_time = failed_at[0] if len(failed_at) else None
    end_time = minutely.index[-1]

    targets = pd.DataFrame(index=minutely.index)
    for h in FORECAST_HORIZONS_MIN:
        targets[f"forecast_temperature_{h}"] = norm["temperature_c"].shift(-h)
        targets[f"forecast_vibration_{h}"] = norm["vibration_mm_s"].shift(-h)
    targets["degradation"] = 1.0 - health

    t = minutely.index.to_series()
    if failure_time is not None:
        hours_left = (failure_time - t).dt.total_seconds() / 3_600
        targets["failure_risk"] = ((hours_left >= 0) & (hours_left <= RISK_HORIZON_H)).astype(float)
        targets["rul"] = hours_left.clip(lower=0, upper=RUL_CAP_H)
        # Rows after the failure point are not part of normal operation.
        keep = t <= failure_time
    else:
        observed_left = (end_time - t).dt.total_seconds() / 3_600
        # Censored life: "no failure within 24 h" is only known with 24 h still observed.
        targets["failure_risk"] = np.where(observed_left >= RISK_HORIZON_H, 0.0, np.nan)
        targets["rul"] = np.nan
        keep = pd.Series(True, index=t.index)

    frame = feats.join(targets)
    frame = frame[usable(feats) & keep]
    frame["machine_id"] = history.machine_id
    frame["machine_type"] = history.machine_type
    life_id = f"{history.machine_id}#{index}"
    frame["life_id"] = life_id
    return LifeRows(history.machine_id, life_id, minutely.index[0], failure_time is not None, frame)


def build_lives(histories: list[MachineHistory]) -> list[LifeRows]:
    lives: list[LifeRows] = []
    for h in histories:
        for i, life in enumerate(split_lives(h.readings)):
            if "sim_health" not in life or life["sim_health"].isna().all():
                continue  # no ground truth (e.g. real hardware): cannot label
            rows = life_rows(h, life, i)
            if rows is not None:
                lives.append(rows)
    return lives


@dataclass
class Split:
    train: list[LifeRows]
    validation: list[LifeRows]
    test: list[LifeRows]


def split_by_life(lives: list[LifeRows], test_fraction: float = 0.25) -> Split:
    """Temporal split per machine, by whole life: the latest lives are the test set, the
    last remaining life is validation (model selection), the rest is training. No life is
    in two sets, and every test life starts after every train life of the same machine."""
    split = Split([], [], [])
    by_machine: dict[str, list[LifeRows]] = {}
    for life in lives:
        by_machine.setdefault(life.machine_id, []).append(life)
    for machine_lives in by_machine.values():
        ordered = sorted(machine_lives, key=lambda r: r.start)
        n_test = max(1, round(len(ordered) * test_fraction)) if len(ordered) >= 3 else 0
        rest, test = ordered[: len(ordered) - n_test], ordered[len(ordered) - n_test :]
        split.test += test
        if len(rest) >= 3:
            split.validation.append(rest[-1])
            split.train += rest[:-1]
        else:
            split.train += rest
    return split


def stack(lives: list[LifeRows], stride: int = TRAIN_STRIDE_MIN) -> pd.DataFrame:
    """Concatenate lives, keeping one row every ``stride`` minutes."""
    if not lives:
        return pd.DataFrame()
    return pd.concat([life.frame.iloc[::stride].assign(life_id=life.life_id) for life in lives])
