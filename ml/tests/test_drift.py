"""Milestone 5: feature drift (PSI, KS), online change detection (ADWIN), concept drift."""

import numpy as np
import pandas as pd

from industrialtwin_ml.drift import PSI_MAJOR, Adwin, Reference, feature_drift, psi


def _ref(values: np.ndarray) -> Reference:
    ref = Reference.fit(pd.Series(values))
    assert ref is not None
    return ref


def test_psi_is_small_for_the_same_distribution_and_large_for_a_shift() -> None:
    rng = np.random.default_rng(0)
    ref = _ref(rng.normal(0, 1, 5000))
    assert psi(ref, rng.normal(0, 1, 1000)) < 0.05
    assert psi(ref, rng.normal(1.0, 1, 1000)) > PSI_MAJOR


def test_feature_drift_needs_psi_and_ks_to_agree() -> None:
    rng = np.random.default_rng(1)
    refs = {"a": _ref(rng.normal(0, 1, 5000)), "b": _ref(rng.normal(0, 1, 5000))}
    current = pd.DataFrame({"a": rng.normal(0, 1, 500), "b": rng.normal(0.8, 1.3, 500)})
    rows = {r["feature"]: r for r in feature_drift(refs, current)}
    assert not rows["a"]["drifted"] and rows["a"]["level"] == "stable"
    assert rows["b"]["drifted"] and rows["b"]["ks_p_value"] < 0.01
    # too few rows: not tested at all (no false alarm from a handful of points)
    assert feature_drift(refs, current.iloc[:10]) == []


def test_reference_requires_enough_data() -> None:
    assert Reference.fit(pd.Series([1.0, 2.0, 3.0])) is None


def test_adwin_detects_a_mean_shift_quickly() -> None:
    rng = np.random.default_rng(2)
    adwin = Adwin()
    for x in rng.normal(0, 1, 300):
        assert not adwin.add(float(x))
    detected_at = None
    for i, x in enumerate(rng.normal(1.5, 1, 300)):
        if adwin.add(float(x)):
            detected_at = i
            break
    assert detected_at is not None and detected_at < 60
    assert adwin.last_change is not None
    assert adwin.last_change["recent_mean"] > adwin.last_change["older_mean"]


def test_adwin_rarely_fires_on_a_stationary_stream() -> None:
    """False-positive behaviour: 20 independent stationary streams of 500 values."""
    alarms = 0
    for seed in range(20):
        adwin = Adwin()
        rng = np.random.default_rng(100 + seed)
        alarms += sum(adwin.add(float(x)) for x in rng.normal(5, 2, 500))
    assert alarms <= 1


def test_adwin_ignores_non_finite_values() -> None:
    adwin = Adwin()
    assert not adwin.add(float("nan"))
    assert len(adwin.window) == 0


def test_concept_drift_shows_up_in_prediction_errors() -> None:
    """Concept drift = the input-output relation changes. Inputs keep their distribution
    (no feature drift) but a fixed model's errors grow; ADWIN on the error stream sees it."""
    rng = np.random.default_rng(3)
    x = rng.normal(0, 1, 800)
    y = np.where(np.arange(800) < 400, 2 * x, 3 * x) + rng.normal(0, 0.1, 800)  # relation changes
    model_pred = 2 * x  # trained before the change
    refs = {"x": _ref(x[:400])}
    assert not feature_drift(refs, pd.DataFrame({"x": x[400:]}))[0]["drifted"]
    adwin = Adwin()
    changes = [i for i, e in enumerate(np.abs(y - model_pred)) if adwin.add(float(e))]
    assert changes and 400 <= changes[0] < 480


def test_references_are_per_machine_so_a_steady_machine_does_not_drift() -> None:
    """Regression: a fleet-pooled reference made every machine look drifted (PSI > 3)."""
    from industrialtwin_ml.anomaly_train import drift_inputs, life_data
    from industrialtwin_ml.dataset import build_lives, split_by_life
    from industrialtwin_ml.synthetic import make_history
    from industrialtwin_ml.train import train

    histories = [make_history("PMP-1", "pump", 1), make_history("FAN-1", "fan", 2)]
    bundle = train(histories, algorithms=("random_forest",), stride=15)
    refs = bundle["anomaly"]["drift"]
    assert set(refs["machines"]) == {"PMP-1", "FAN-1"} and set(refs["types"]) == {"pump", "fan"}
    data = life_data(histories)
    test_ids = {lf.life_id for lf in split_by_life(build_lives(histories)).test}
    healthy_test = [
        d
        for d in data.values()
        if d.life_id in test_ids and d.machine_id == "PMP-1" and d.normal.mean() > 0.9
    ]
    assert healthy_test, "a steady test life"
    life = healthy_test[0]
    model = bundle["anomaly"]["models"]["pump"]
    rows = feature_drift(
        refs["machines"]["PMP-1"], drift_inputs(model, life.normalized)[life.normal]
    )
    assert not any(r["drifted"] and r["level"] == "major" for r in rows), rows


def test_a_sensor_offset_on_a_steady_machine_is_feature_drift() -> None:
    """The same steady machine with a recalibrated (offset) temperature sensor drifts."""
    from industrialtwin_ml.anomaly_train import drift_inputs, life_data
    from industrialtwin_ml.synthetic import make_history
    from industrialtwin_ml.train import train

    histories = [make_history("PMP-1", "pump", 1), make_history("FAN-1", "fan", 2)]
    bundle = train(histories, algorithms=("random_forest",), stride=15)
    life = next(
        d
        for d in life_data(histories).values()
        if d.machine_id == "PMP-1" and d.normal.mean() > 0.9
    )
    shifted = life.normalized.copy()
    shifted["temperature_c"] += 0.15  # ~4.5 degC on this machine's limit scale
    rows = {
        r["feature"]: r
        for r in feature_drift(
            bundle["anomaly"]["drift"]["machines"]["PMP-1"],
            drift_inputs(bundle["anomaly"]["models"]["pump"], shifted)[life.normal],
        )
    }
    assert rows["temperature_c:residual"]["drifted"]
    assert not rows["utilization_pct"]["drifted"]
