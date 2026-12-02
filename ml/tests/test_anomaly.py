"""Milestone 5: multivariate anomaly detection, known vs unseen faults, uncertainty.

Synthetic histories with injected transient faults (``industrialtwin_ml.synthetic``). They
test behaviour (detects, separates, explains, stays quiet on normal data), not real-world
accuracy.
"""

from typing import Any

import numpy as np
import pandas as pd
import pytest

from industrialtwin_ml.anomaly import SENSORS, categorize
from industrialtwin_ml.anomaly_train import life_data
from industrialtwin_ml.data import MachineHistory, to_minutely
from industrialtwin_ml.features import FEATURE_COLUMNS, normalize
from industrialtwin_ml.novelty import classify
from industrialtwin_ml.predict import Predictor
from industrialtwin_ml.synthetic import LIMITS, inject_fault, make_history, make_life
from industrialtwin_ml.train import train

KNOWN = ("overheating", "pressure_drop", "power_surge", "bearing_wear")


@pytest.fixture(scope="module")
def fault_histories() -> list[MachineHistory]:
    # 3 faults per life so every known fault has several training episodes.
    return [
        make_history(f"PMP-{i}", "pump", seed=i, lives=6, faults=KNOWN, faults_per_life=3)
        for i in (1, 2)
    ] + [
        make_history(f"FAN-{i}", "fan", seed=10 + i, lives=6, faults=KNOWN, faults_per_life=3)
        for i in (1, 2)
    ]


@pytest.fixture(scope="module")
def bundle(fault_histories: list[MachineHistory]) -> dict[str, Any]:
    return train(fault_histories, algorithms=("random_forest",), stride=15)


@pytest.fixture(scope="module")
def predictor(bundle: dict[str, Any]) -> Predictor:
    return Predictor(bundle)


def _fresh_life(seed: int, minutes: int = 240) -> pd.DataFrame:
    """A healthy life after all training data (no fault, constant health)."""
    rng = np.random.default_rng(seed)
    life = make_life(rng, pd.Timestamp("2027-01-01", tz="UTC"), minutes, rate=0.0)
    life["sim_scenario"] = life["sim_scenario"].astype(object)
    return life


def _assess_window(predictor: Predictor, life: pd.DataFrame, minutes: range) -> list[Any]:
    """Assess each minute end in ``minutes`` (index positions) using only data up to it."""
    return [predictor.assess(life.iloc[: m + 1], LIMITS, "pump") for m in minutes]


def test_layer_is_in_the_bundle_with_evaluation(bundle: dict[str, Any]) -> None:
    layer = bundle["anomaly"]
    assert set(layer["models"]) == {"pump", "fan"}
    det = layer["evaluation"]["detection"]
    assert {
        "isolation_forest",
        "mahalanobis",
        "autoencoder",
        "ensemble",
        "limit_rule_baseline",
    } <= set(det)
    # thresholds are percentiles of held-out normal scores: warning < critical
    for t in layer["evaluation"]["thresholds"].values():
        for warning, critical in t.values():
            assert warning < critical


def test_ensemble_detects_known_faults_with_few_false_alarms(bundle: dict[str, Any]) -> None:
    ens = bundle["anomaly"]["evaluation"]["detection"]["ensemble"]
    assert ens["false_positive_rate"] <= 0.02
    assert ens["faults"], "test lives contain faults"
    for fault, stats in ens["faults"].items():
        assert stats["episode_detection_rate"] >= 0.75, fault


def test_normal_operation_stays_quiet(predictor: Predictor) -> None:
    life = _fresh_life(seed=101)
    results = _assess_window(predictor, life, range(60, 240, 5))
    flagged = [r for r in results if r is not None and r.severity != "normal"]
    assert len(flagged) / len(results) <= 0.05
    assert all(r is not None and r.status in ("known_operating", "uncertain") for r in results)


def test_load_conditioning_catches_a_combination_no_single_limit_sees(predictor: Predictor) -> None:
    """Temperature that is normal at full load but not at low load: multivariate only."""
    life = _fresh_life(seed=102)
    seg = life.index[150:210]
    life.loc[seg, "utilization_pct"] = 35.0  # low load...
    life.loc[seg, "current_a"] = 25 + 10 * 0.35  # ...electrical readings follow the load...
    life.loc[seg, "power_kw"] = 12 + 5 * 0.35
    life.loc[seg, "temperature_c"] = 60 + 15 * 0.95  # ...but temperature stays at full-load level
    # each reading alone stays below its warning limit
    assert (life.loc[seg, "temperature_c"] < LIMITS["temperature_c"]["warn_high"]).all()
    results = _assess_window(predictor, life, range(170, 210, 5))
    assert sum(r is not None and r.severity != "normal" for r in results) >= len(results) // 2
    flagged = [r for r in results if r is not None and r.severity != "normal"]
    assert flagged[-1].contributions[0]["sensor"] == "temperature_c"
    assert flagged[-1].category == "thermal"


@pytest.mark.parametrize(
    ("fault", "sensor", "category"),
    [
        ("overheating", "temperature_c", "thermal"),
        ("pressure_drop", "pressure_bar", "pressure"),
        ("power_surge", None, "power"),
        ("bearing_wear", "vibration_mm_s", "vibration"),
    ],
)
def test_known_fault_is_detected_explained_and_recognised(
    predictor: Predictor, fault: str, sensor: str | None, category: str
) -> None:
    life = _fresh_life(seed=200 + len(fault))
    inject_fault(life, fault, start=150, minutes=60, rng=np.random.default_rng(0))
    results = [r for r in _assess_window(predictor, life, range(175, 210, 3)) if r is not None]
    anomalous = [r for r in results if r.severity != "normal"]
    assert len(anomalous) >= len(results) // 2, fault
    top = anomalous[-1].contributions[0]["sensor"]
    if sensor:
        assert top == sensor
    else:
        assert top in ("current_a", "power_kw")
    assert anomalous[-1].category == category
    assert abs(sum(c["share"] for c in anomalous[-1].contributions) - 1) < 0.01
    known = sum(r.status == "known_fault" for r in anomalous)
    assert known >= len(anomalous) // 2, f"{fault}: {[r.status for r in anomalous]}"


def test_unseen_fault_pattern_raises_an_investigation_alert(predictor: Predictor) -> None:
    """A combined mechanical + electrical fault that never occurred in training."""
    life = _fresh_life(seed=301)
    inject_fault(life, "mechanical_electrical", start=150, minutes=70, rng=np.random.default_rng(1))
    results = [r for r in _assess_window(predictor, life, range(185, 220, 3)) if r is not None]
    anomalous = [r for r in results if r.severity != "normal"]
    assert anomalous
    unseen = [r for r in anomalous if r.status == "unseen_pattern"]
    assert len(unseen) >= len(anomalous) // 2, [r.status for r in anomalous]
    assert all(r.alert for r in unseen)
    assert any("does not resemble" in " ".join(r.reasons) for r in unseen)


def test_fast_degradation_is_detected_without_changing_predictions(predictor: Predictor) -> None:
    """M4's lesson: a fault ~10x faster than any training life. It is detected as anomalous
    (and, being a degradation, matches the known wear pattern rather than "unseen"); the
    M4 prediction is exactly what it would have been without the assessment."""
    rng = np.random.default_rng(5)
    healthy = make_life(rng, pd.Timestamp("2027-02-01", tz="UTC"), 300, rate=0.0)
    start = healthy.index[-1] + pd.Timedelta(minutes=1)
    fast = make_life(rng, start, 120, rate=0.6)
    life = pd.concat([healthy, fast])
    life["sim_scenario"] = None
    upto = life.iloc[: 300 + 45]  # 45 minutes into the fast fault
    before = predictor.predict(upto, LIMITS, "pump")
    result = predictor.assess(upto, LIMITS, "pump")
    after = predictor.predict(upto, LIMITS, "pump")
    assert before is not None and after is not None and result is not None
    assert before.failure_risk == after.failure_risk  # assessment never touches predictions
    assert result.severity != "normal"
    assert result.status != "known_operating", result.reasons


def test_missing_data_is_uncertain_not_normal(predictor: Predictor) -> None:
    life = _fresh_life(seed=401)
    life.loc[life.index[150:], ["temperature_c", "vibration_mm_s", "pressure_bar"]] = np.nan
    life.loc[life.index[150:], ["current_a", "power_kw"]] = np.nan
    result = predictor.assess(life.iloc[:230], LIMITS, "pump")
    assert result is not None
    assert result.status == "uncertain"
    assert result.data_completeness < 0.6


def test_classify_rules() -> None:
    from industrialtwin_ml.anomaly import Assessment

    normal = Assessment("normal", 0, 0, {})
    warn = Assessment("warning", 2, 0, {})
    inside = {"outside": False}
    outside = {"outside": True}
    assert classify(normal, inside, None, 1.0)[0] == "known_operating"
    assert classify(normal, outside, None, 1.0)[:2] == ("uncertain", True)
    assert classify(warn, inside, (0.5, 1.0, "overheating"), 1.0)[:2] == ("known_fault", False)
    assert classify(warn, inside, (2.0, 1.0, "overheating"), 1.0)[:2] == ("unseen_pattern", True)
    assert classify(warn, outside, (0.5, 1.0, "overheating"), 1.0)[0] == "unseen_pattern"
    assert classify(warn, inside, None, 0.3)[0] == "uncertain"


def test_categories() -> None:
    assert categorize([]) == "data_quality"
    assert (
        categorize(
            [{"sensor": "vibration_mm_s", "share": 0.5}, {"sensor": "current_a", "share": 0.4}]
        )
        == "mechanical_electrical"
    )
    assert categorize([{"sensor": "pressure_bar", "share": 0.9}]) == "pressure"


def test_detector_inputs_never_use_ground_truth_or_the_future(
    fault_histories: list[MachineHistory],
) -> None:
    from industrialtwin_ml.anomaly import DETECTOR_COLUMNS

    assert not any("sim_" in c or "health" in c for c in DETECTOR_COLUMNS)
    data = next(iter(life_data(fault_histories[:1]).values()))
    from industrialtwin_ml.anomaly import NormalBehaviourModel

    model = NormalBehaviourModel("pump").fit(
        [(data.normalized, data.normal)], [(data.normalized, data.normal)]
    )
    before = model.inputs(data.normalized)
    cut = data.normalized.index[200]
    tampered = data.normalized.copy()
    tampered.loc[tampered.index > cut, list(SENSORS)] *= 3
    after = model.inputs(tampered)
    pd.testing.assert_frame_equal(before.loc[:cut], after.loc[:cut])


def test_m4_bundles_still_load_and_predict(bundle: dict[str, Any]) -> None:
    m4 = {k: v for k, v in bundle.items() if k != "anomaly"} | {"schema": 3}
    p = Predictor(m4)
    life = _fresh_life(seed=501)
    assert p.predict(life.iloc[:200], LIMITS, "pump") is not None
    assert p.assess(life.iloc[:200], LIMITS, "pump") is None
    assert not p.has_anomaly_layer


def test_minutes_and_features_columns_unchanged() -> None:
    """M5 must not change M4's feature contract."""
    life = _fresh_life(seed=601, minutes=90)
    norm = normalize(to_minutely(life), LIMITS)
    assert set(norm.columns) >= set(SENSORS)
    assert len(FEATURE_COLUMNS) == len(set(FEATURE_COLUMNS))


def test_machine_type_with_too_little_normal_data_is_skipped_not_fatal() -> None:
    """Regression (CI e2e): a type without enough normal minutes got no model, and the
    evaluation then crashed looking up its test lives."""
    rich = [make_history(f"PMP-{i}", "pump", seed=i, lives=6, faults=KNOWN) for i in (1, 2)]
    sparse = make_history("GBX-1", "gearbox", seed=9, lives=3)
    # Keep only 150 minutes per life: far too few normal minutes to model gearboxes.
    from industrialtwin_ml.data import split_lives

    sparse.readings = pd.concat(life.iloc[:150] for life in split_lives(sparse.readings))
    bundle = train([*rich, sparse], algorithms=("random_forest",), stride=15)
    layer = bundle["anomaly"]
    assert (
        "gearbox" not in layer["models"]
        and "gearbox" in layer["evaluation"]["skipped_machine_types"]
    )
    assert "pump" in layer["models"]
    life = _fresh_life(seed=701)
    result = Predictor(bundle).assess(life.iloc[:200], LIMITS, "gearbox")
    assert result is not None and result.status == "uncertain"


def test_validation_life_without_normal_minutes_is_skipped_not_fatal() -> None:
    """Regression (CI e2e): a validation life existed but held no normal minutes (a worn
    fragment), and fitting the thresholds crashed on zero rows."""
    from industrialtwin_ml.data import split_lives

    rich = [make_history(f"PMP-{i}", "pump", seed=i, lives=6, faults=KNOWN) for i in (1, 2)]
    worn = make_history("GBX-1", "gearbox", seed=9, lives=8)
    lives = split_lives(worn.readings)
    # 8 lives: 2 test, 1 validation (the 6th), 5 train with enough normal minutes.
    lives[5] = lives[5].assign(sim_health=0.6)  # the validation life: worn throughout
    worn.readings = pd.concat(lives)
    bundle = train([*rich, worn], algorithms=("random_forest",), stride=15)
    layer = bundle["anomaly"]
    assert "gearbox" in layer["evaluation"]["skipped_machine_types"]
    assert "pump" in layer["models"]


def test_rapid_transient_reaches_the_assessment_but_not_the_predictions(
    predictor: Predictor,
) -> None:
    """1 Hz data through the shared minute aggregation: a 15-second pressure dip in the last
    complete minute is reported by the high-frequency path; model inputs (one value per
    minute) and therefore predictions are unchanged."""
    from industrialtwin_ml.minutes import aggregate_minutes
    from industrialtwin_ml.synthetic import make_live

    t0 = pd.Timestamp("2027-03-01", tz="UTC")
    raw = make_live(np.random.default_rng(11), t0, 130)
    until = t0 + pd.Timedelta(minutes=131)
    dip_start = t0 + pd.Timedelta(minutes=129, seconds=20)
    faulty = raw.copy()
    window = (faulty.index >= dip_start) & (faulty.index < dip_start + pd.Timedelta(seconds=15))
    faulty.loc[window, "pressure_bar"] *= 0.6
    clean, dipped = aggregate_minutes(raw, until=until), aggregate_minutes(faulty, until=until)

    result = predictor.assess(dipped, LIMITS, "pump")
    assert result is not None and result.fast_path is not None
    assert (
        result.fast_path["flagged"] and result.fast_path["sensors"][0]["sensor"] == "pressure_bar"
    )
    assert result.severity != "normal"
    assert result.reasons[0].startswith("rapid change within a minute")
    clean_result = predictor.assess(clean, LIMITS, "pump")
    assert clean_result is not None and clean_result.fast_path is not None
    assert not clean_result.fast_path["flagged"]
    a, b = predictor.predict(clean, LIMITS, "pump"), predictor.predict(dipped, LIMITS, "pump")
    assert a is not None and b is not None and a.to_dict() == b.to_dict()
