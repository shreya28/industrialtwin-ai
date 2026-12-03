import numpy as np
import pandas as pd
import pytest

from industrialtwin_ml.config import RISK_HORIZON_H, RUL_CAP_H
from industrialtwin_ml.data import MachineHistory, split_lives, to_minutely
from industrialtwin_ml.dataset import LifeRows, build_lives, split_by_life
from industrialtwin_ml.features import (
    FEATURE_COLUMNS,
    FeatureValidationError,
    build_features,
    denormalize,
    normalize,
    validate_features,
)
from tests.conftest import LIMITS


def test_normalize_uses_limit_scale_and_inverts(histories: list[MachineHistory]) -> None:
    frame = to_minutely(histories[0].readings.iloc[:200])
    norm = normalize(frame, LIMITS)
    # temperature: warning 80 -> 2/3, alarm 90 -> 1
    probe = pd.DataFrame({m: [np.nan] for m in frame.columns if m != "sim_health"})
    probe["temperature_c"] = [80.0]
    assert normalize(probe, LIMITS)["temperature_c"].iloc[0] == pytest.approx(2 / 3)
    for metric in ("temperature_c", "vibration_mm_s", "pressure_bar", "rpm"):
        v = float(frame[metric].iloc[50])
        assert denormalize(metric, float(norm[metric].iloc[50]), LIMITS) == pytest.approx(v)


def test_metric_without_limits_is_missing_not_invented(histories: list[MachineHistory]) -> None:
    frame = to_minutely(histories[0].readings.iloc[:100])
    norm = normalize(frame, {k: v for k, v in LIMITS.items() if k != "current_a"})
    assert norm["current_a"].isna().all()


def test_features_never_look_ahead(histories: list[MachineHistory]) -> None:
    norm = normalize(to_minutely(histories[0].readings.iloc[:600]), LIMITS)
    before = build_features(norm, "pump")
    cut = norm.index[300]
    tampered = norm.copy()
    tampered.loc[tampered.index > cut] = tampered.loc[tampered.index > cut] * 5 + 3
    after = build_features(tampered, "pump")
    pd.testing.assert_frame_equal(before.loc[:cut], after.loc[:cut])
    assert not before.loc[cut:].iloc[5:].equals(after.loc[cut:].iloc[5:])  # sanity


def test_no_ground_truth_or_state_in_features() -> None:
    assert not any("health" in c or "scenario" in c or "state" in c for c in FEATURE_COLUMNS)


def test_short_gaps_are_bridged_long_gaps_stay_missing(histories: list[MachineHistory]) -> None:
    norm = normalize(to_minutely(histories[0].readings.iloc[:300]), LIMITS)
    norm.iloc[100:103, 0] = np.nan  # 3-minute gap: bridged
    norm.iloc[200:220, 0] = np.nan  # 20-minute gap: mostly missing
    feats = build_features(norm, "pump")
    col = FEATURE_COLUMNS[0]  # temperature_c__last
    assert feats[col].iloc[100:103].notna().all()
    assert feats[col].iloc[206:220].isna().all()
    assert feats["temperature_c__missing60"].iloc[219] > 0.3


def test_validation_rejects_bad_features(histories: list[MachineHistory]) -> None:
    feats = build_features(normalize(to_minutely(histories[0].readings.iloc[:200]), LIMITS), "pump")
    assert list(validate_features(feats).columns) == FEATURE_COLUMNS
    with pytest.raises(FeatureValidationError, match="missing"):
        validate_features(feats.drop(columns=[FEATURE_COLUMNS[3]]))
    bad = feats.copy()
    bad.iloc[5, 0] = np.inf
    with pytest.raises(FeatureValidationError, match="infinite"):
        validate_features(bad)
    bad = feats.copy()
    bad.iloc[5, 0] = 1e6
    with pytest.raises(FeatureValidationError, match="implausibly"):
        validate_features(bad)


def test_lives_split_at_maintenance_gaps(histories: list[MachineHistory]) -> None:
    assert len(split_lives(histories[0].readings)) == 6


def test_labels(histories: list[MachineHistory]) -> None:
    lives = build_lives(histories)
    failed = [life for life in lives if life.failed]
    healthy = [life for life in lives if not life.failed]
    assert failed and healthy

    f = failed[0].frame
    hours_left = f["rul"]
    assert (hours_left <= RUL_CAP_H).all() and hours_left.iloc[-1] == 0
    assert set(f.loc[hours_left <= RISK_HORIZON_H, "failure_risk"]) == {1.0}
    assert set(f.loc[hours_left > RISK_HORIZON_H, "failure_risk"]) <= {0.0}

    h = healthy[0].frame
    assert h["rul"].isna().all()
    # Censored: the last 24 h of a life without failure are unknown, not "no failure".
    last_day = h.index > h.index[-1] - pd.Timedelta(hours=RISK_HORIZON_H)
    assert h.loc[last_day, "failure_risk"].isna().all()


def test_split_is_by_life_and_temporal(histories: list[MachineHistory]) -> None:
    split = split_by_life(build_lives(histories))
    ids = [{life.life_id for life in part} for part in (split.train, split.validation, split.test)]
    assert not (ids[0] & ids[1]) and not (ids[0] & ids[2]) and not (ids[1] & ids[2])
    for machine in {life.machine_id for life in split.test}:
        train_end = max(lf.frame.index.max() for lf in split.train if lf.machine_id == machine)
        test_start = min(lf.frame.index.min() for lf in split.test if lf.machine_id == machine)
        assert test_start > train_end


def test_split_needs_four_lives_per_machine_for_validation(
    histories: list[MachineHistory],
) -> None:
    """With 3 lives a machine gives 1 test + 2 train and no validation life; training needs
    at least 4 per machine (the end-to-end run replays exactly that many)."""
    lives = build_lives(histories)

    def first(n: int) -> list[LifeRows]:
        out: list[LifeRows] = []
        seen: dict[str, int] = {}
        for life in sorted(lives, key=lambda r: r.start):
            seen[life.machine_id] = seen.get(life.machine_id, 0) + 1
            if seen[life.machine_id] <= n:
                out.append(life)
        return out

    three, four = split_by_life(first(3)), split_by_life(first(4))
    assert three.test and three.train and not three.validation
    assert four.test and four.train and four.validation


def test_cross_validation_folds_never_split_a_life(histories: list[MachineHistory]) -> None:
    from sklearn.model_selection import GroupKFold

    from industrialtwin_ml.dataset import stack
    from industrialtwin_ml.train import task_data

    split = split_by_life(build_lives(histories))
    data = task_data(stack(split.train + split.validation, 5), "failure_risk")
    assert data.groups is not None
    for fit_idx, eval_idx in GroupKFold(n_splits=5).split(data.X, data.y, data.groups):
        assert not set(data.groups[fit_idx]) & set(data.groups[eval_idx])
