from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from industrialtwin_ml.data import MachineHistory
from industrialtwin_ml.features import FEATURE_COLUMNS
from industrialtwin_ml.models import load_xgboost
from industrialtwin_ml.predict import BundleError, Predictor, find_bundle
from industrialtwin_ml.train import model_card, save, train
from tests.conftest import LIMITS, make_life


def _algorithms() -> tuple[str, ...]:
    try:
        load_xgboost()
        return ("random_forest", "gradient_boosting", "xgboost")
    except RuntimeError:  # e.g. macOS without libomp; CI (Linux) runs all three
        return ("random_forest", "gradient_boosting")


@pytest.fixture(scope="module")
def bundle(histories: list[MachineHistory]) -> dict[str, Any]:
    return train(histories, algorithms=_algorithms(), seed=7, stride=10)


def test_bundle_has_every_task_with_metrics(bundle: dict[str, Any]) -> None:
    assert set(bundle["tasks"]) == {
        "forecast_temperature",
        "forecast_vibration",
        "degradation",
        "rul",
        "failure_risk",
    }
    for task in bundle["tasks"].values():
        assert task["selected"] in _algorithms()
        assert "selected" in task["test"]
        assert any(name.startswith("baseline") for name in task["test"])
    risk = bundle["tasks"]["failure_risk"]["test"]["selected"]
    assert {"precision", "recall", "f1", "roc_auc"} <= set(risk)
    deg = bundle["tasks"]["degradation"]["test"]["selected"]
    assert {"mae", "rmse", "r2"} <= set(deg)


def test_models_beat_the_naive_baseline_on_learnable_data(bundle: dict[str, Any]) -> None:
    deg = bundle["tasks"]["degradation"]["test"]
    assert deg["selected"]["mae"] < deg["baseline_mean"]["mae"]


def test_training_is_reproducible(histories: list[MachineHistory], bundle: dict[str, Any]) -> None:
    again = train(histories, algorithms=("random_forest",), seed=7, stride=10)
    first = bundle["tasks"]["degradation"]["test"]["random_forest"]["mae"]
    assert again["tasks"]["degradation"]["test"]["random_forest"]["mae"] == first


def _recent(rate: float, minutes: int = 180) -> pd.DataFrame:
    rng = np.random.default_rng(11)
    return make_life(rng, pd.Timestamp("2026-03-01", tz="UTC"), minutes, rate)


def test_prediction_outputs(bundle: dict[str, Any]) -> None:
    p = Predictor(bundle)
    out = p.predict(_recent(rate=0.0), LIMITS, "pump")
    assert out is not None
    assert 0 <= out.degradation <= 1 and 0 <= out.failure_risk <= 1
    assert [f.horizon_min for f in out.temperature] == [15, 30, 60]
    for f in out.temperature:
        assert f.value is not None and f.low is not None and f.high is not None
        assert 30 < f.value < 120 and f.low <= f.value <= f.high
    assert out.confidence in {"high", "medium", "low"}
    assert out.rul_hours is None  # healthy machine: no degradation trend -> no RUL


def test_degrading_machine_gets_higher_risk_than_healthy(bundle: dict[str, Any]) -> None:
    p = Predictor(bundle)
    healthy = p.predict(_recent(rate=0.0), LIMITS, "pump")
    worn = p.predict(_recent(rate=0.25, minutes=170), LIMITS, "pump")  # near failure
    assert healthy is not None and worn is not None
    assert worn.degradation > healthy.degradation
    assert worn.failure_risk > healthy.failure_risk


def test_insufficient_history_returns_none(bundle: dict[str, Any]) -> None:
    assert Predictor(bundle).predict(_recent(0.0, minutes=10), LIMITS, "pump") is None


def test_serialization_round_trip(bundle: dict[str, Any], tmp_path: Path) -> None:
    target = save(bundle, tmp_path)
    assert (target / "metrics.json").exists() and (target / "MODEL_CARD.md").exists()
    loaded = Predictor.load(find_bundle(tmp_path))
    recent = _recent(0.05)
    assert loaded.predict(recent, LIMITS, "pump") == Predictor(bundle).predict(
        recent, LIMITS, "pump"
    )


def test_incompatible_bundles_are_refused(bundle: dict[str, Any], tmp_path: Path) -> None:
    with pytest.raises(BundleError, match="schema"):
        Predictor({**bundle, "schema": 99})
    with pytest.raises(BundleError, match="features"):
        Predictor({**bundle, "feature_columns": FEATURE_COLUMNS[:-1]})
    with pytest.raises(BundleError, match="LATEST"):
        find_bundle(tmp_path / "empty")


def test_model_card_states_synthetic_evaluation(bundle: dict[str, Any]) -> None:
    card = model_card(bundle)
    assert "Synthetic-data evaluation" in card and "not" in card
    assert "baseline" in card


def test_threshold_does_not_degenerate_when_failures_are_common() -> None:
    """Regression: max-F1 picked ~0 (flag everything) when 75 % of tuning rows were positive."""
    import numpy as np

    from industrialtwin_ml.evaluate import best_threshold, classification_metrics

    rng = np.random.default_rng(0)
    y = (rng.random(4000) < 0.75).astype(int)
    proba = np.clip(0.3 + 0.4 * y + rng.normal(0, 0.15, len(y)), 0, 1)  # informative score
    threshold = best_threshold(y, proba)
    assert 0.3 < threshold < 0.7
    assert classification_metrics(y, proba, threshold)["precision"] > 0.9


def test_early_warning_level_is_learned_below_the_alert_threshold(bundle: dict[str, Any]) -> None:
    risk = bundle["tasks"]["failure_risk"]
    early = risk["early_warning"]
    assert 0 <= early["threshold"] <= risk["threshold"]
    # Alarm budget: flags at most 20 % of non-failing periods out of fold.
    assert early["cv"]["false_positive_rate"] <= early["max_false_positive_rate"] + 1e-9
    assert {"precision", "recall", "false_positive_rate"} <= set(early["test"])
