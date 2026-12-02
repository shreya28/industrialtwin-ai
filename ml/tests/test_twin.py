"""Digital twin: what-if simulation accuracy, outcomes, optimisation constraints and
recommendations (milestone 6)."""

import math
import random
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from industrialtwin_common.fleet import MachineSpec, load_fleet
from industrialtwin_common.messages import Scenario
from industrialtwin_common.physics import MachineModel

from industrialtwin_ml.predict import Predictor
from industrialtwin_ml.synthetic import make_history
from industrialtwin_ml.train import train
from industrialtwin_ml.twin.optimize import OBJECTIVES, Weights, optimize, pareto_front
from industrialtwin_ml.twin.outcomes import (
    EXTRAPOLATION_SOURCE,
    MAX_OUT_OF_RANGE,
    PROXIMITY_SOURCE,
    compare,
    downtime_risk,
    model_in_range,
    model_outlook,
    summarize,
)
from industrialtwin_ml.twin.recommend import recommendations
from industrialtwin_ml.twin.whatif import (
    SPEED_PCT_RANGE,
    AbnormalCondition,
    OperatingPoint,
    TwinInputError,
    controls,
    expected_output,
    simulate,
    validate,
)

FLEET = load_fleet(Path(__file__).resolve().parents[2] / "services/simulator/fleet.json")
SPECS = {m.machine_id: m for m in FLEET.machines}
T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _steady(spec: MachineSpec, point: OperatingPoint, health: float = 1.0) -> Any:
    calm = spec.model_copy(update={"utilization_volatility": 0.0})
    frame = simulate(calm, point, start_health=health, horizon_min=90, start=T0, seed=1)
    return frame.iloc[-15:].mean()


# --- the shared physics model is unchanged by default -----------------------------------------


def test_shared_physics_is_unchanged_for_the_simulator() -> None:
    """Golden values recorded from the physics module as it was on main (milestone 5), for
    the same seed and steps: moving it to the shared library and adding the what-if controls
    (None by default) must not change a single reading."""
    model = MachineModel(SPECS["CMP-302"], random.Random(5))  # noqa: S311 - test noise
    last = None
    for i in range(400):
        if i == 100:
            model.inject(Scenario.BEARING_WEAR, 0.8)
        last = model.step(7.0)
    assert last is not None and last.model_dump() == {
        "temperature_c": 62.79,
        "vibration_mm_s": 7.018,
        "pressure_bar": 7.3569,
        "current_a": 32.72,
        "power_kw": 19.521,
        "rpm": 2204.0,
        "utilization_pct": 42.22,
    }


# --- simulation accuracy against the physics' closed forms -----------------------------------


def test_vfd_pump_power_follows_the_affinity_law() -> None:
    spec = SPECS["PMP-101"]
    full = _steady(spec, OperatingPoint(72, 100))
    for speed in (60, 80, 90):
        part = _steady(spec, OperatingPoint(72, speed))
        assert part["power_kw"] / full["power_kw"] == pytest.approx((speed / 100) ** 3, rel=0.02)
        assert part["rpm"] == pytest.approx(spec.rated_rpm * speed / 100, rel=0.01)
        # pressure ~ speed^2 (affinity), at the same load
        assert part["pressure_bar"] / full["pressure_bar"] == pytest.approx(
            (speed / 100) ** 2, rel=0.03
        )


def test_steady_temperature_follows_the_thermal_model_and_ambient() -> None:
    spec = SPECS["MTR-201"]
    base = _steady(spec, OperatingPoint(65))
    warmer = _steady(spec, OperatingPoint(65, ambient_c=spec.ambient_c + 10))
    assert warmer["temperature_c"] - base["temperature_c"] == pytest.approx(10, abs=0.3)
    # Closed form: ambient + rise * (input / rated input) ** 1.2 + friction(health)
    rated_input = spec.rated_power_kw / spec.efficiency
    expect = spec.ambient_c + spec.full_load_temp_rise_c * math.pow(
        base["power_kw"] / rated_input, 1.2
    )
    assert base["temperature_c"] == pytest.approx(expect, abs=0.5)


def test_higher_load_raises_power_and_temperature_on_a_fixed_speed_machine() -> None:
    spec = SPECS["GBX-501"]
    low, high = _steady(spec, OperatingPoint(50)), _steady(spec, OperatingPoint(90))
    assert high["power_kw"] > low["power_kw"] and high["temperature_c"] > low["temperature_c"]


def test_runs_are_deterministic_and_share_noise() -> None:
    spec = SPECS["FAN-401"]
    a = simulate(spec, OperatingPoint(68), start_health=0.9, horizon_min=30, start=T0, seed=3)
    b = simulate(spec, OperatingPoint(68), start_health=0.9, horizon_min=30, start=T0, seed=3)
    assert a.equals(b)
    assert list(a.index) == list(
        simulate(spec, OperatingPoint(50), start_health=0.9, horizon_min=30, start=T0).index
    )


def test_a_setpoint_change_is_a_transition_from_the_current_point() -> None:
    spec = SPECS["PMP-101"]
    frame = simulate(
        spec,
        OperatingPoint(72, 60),
        initial=OperatingPoint(72),
        start_health=0.97,
        horizon_min=40,
        start=T0,
    )
    temp = frame["temperature_c"]
    assert temp.iloc[0] > temp.iloc[-1] + 3  # cools down over the thermal time constant


def test_abnormal_conditions_change_the_outcome() -> None:
    spec = SPECS["PMP-101"]
    base = simulate(spec, OperatingPoint(72), start_health=0.97, horizon_min=120, start=T0)
    hot = simulate(
        spec,
        OperatingPoint(72),
        start_health=0.97,
        horizon_min=120,
        start=T0,
        condition=AbnormalCondition(Scenario.OVERHEATING, 1.0, start_min=10),
    )
    worn = simulate(
        spec,
        OperatingPoint(72),
        start_health=0.97,
        horizon_min=120,
        start=T0,
        condition=AbnormalCondition(Scenario.DEGRADATION, 1.0),
    )
    assert hot["temperature_c"].iloc[-1] > base["temperature_c"].iloc[-1] + 10
    assert summarize(spec, hot)["limits"]["sensors"]["temperature_c"]["minutes_beyond_warning"] > 0
    assert worn["health"].iloc[-1] < base["health"].iloc[-1] - 0.3


@pytest.mark.parametrize(
    ("machine", "point"),
    [
        ("GBX-501", OperatingPoint(70, speed_pct=80)),  # fixed speed
        ("PMP-101", OperatingPoint(150)),
        ("PMP-101", OperatingPoint(70, speed_pct=120)),  # no overspeed
        ("PMP-101", OperatingPoint(70, ambient_c=80)),
    ],
)
def test_requests_outside_the_twins_range_are_refused(machine: str, point: OperatingPoint) -> None:
    with pytest.raises(TwinInputError):
        simulate(SPECS[machine], point, start_health=1.0, horizon_min=10, start=T0)


# --- outcomes ---------------------------------------------------------------------------------


def test_health_stress_is_one_at_rated_operation_and_energy_adds_up() -> None:
    spec = SPECS["FAN-401"]
    calm = spec.model_copy(update={"utilization_volatility": 0.0})
    frame = simulate(calm, OperatingPoint(100, 100), start_health=1.0, horizon_min=90, start=T0)
    s = summarize(spec, frame.iloc[30:])
    assert s["health_stress"]["index"] == pytest.approx(1.0, abs=0.05)
    assert s["energy_kwh"] == pytest.approx(frame["power_kw"].iloc[30:].sum() / 60, rel=1e-3)
    slow = summarize(
        spec, simulate(calm, OperatingPoint(68, 70), start_health=1.0, horizon_min=90, start=T0)
    )
    assert compare(s, slow)["mean_power_kw"]["change"] < 0


# --- optimisation -----------------------------------------------------------------------------


@pytest.fixture(scope="module")
def two_lever() -> dict[str, Any]:
    spec = SPECS["CMP-302"]
    current = OperatingPoint(spec.utilization_target)
    demand = round(100 * expected_output(spec, current), 1)
    return optimize(
        spec,
        current,
        start_health=spec.initial_health,
        demand_pct=demand,
        weights=Weights(),
        start=T0,
    ) | {"demand": demand}


def test_every_feasible_point_meets_demand_inside_warning_limits(two_lever: dict[str, Any]) -> None:
    spec = SPECS["CMP-302"]
    for c in two_lever["pareto"]:
        assert c["feasible"] and not c["violations"]
        point = OperatingPoint(**c["point"])
        assert 100 * expected_output(spec, point) >= two_lever["demand"] - 0.05
    best = two_lever["best"]
    assert all(
        s["minutes_beyond_warning"] == 0 for s in best["summary"]["limits"]["sensors"].values()
    )


def test_pareto_points_are_not_dominated(two_lever: dict[str, Any]) -> None:
    values = np.array([[c["objectives"][o] for o in OBJECTIVES] for c in two_lever["pareto"]])
    for row in values:
        assert not np.any(np.all(values <= row, axis=1) & np.any(values < row, axis=1))


def test_a_change_is_recommended_only_for_a_real_simulated_gain(two_lever: dict[str, Any]) -> None:
    assert two_lever["recommend_change"] and two_lever["weighted_gain_pct"] >= 1.0
    base, best = two_lever["baseline"]["objectives"], two_lever["best"]["objectives"]
    assert best["energy_kw"] < base["energy_kw"]
    recs = recommendations(SPECS["CMP-302"], two_lever)
    assert recs[0]["kind"] == "optimize" and recs[0]["actions"] and recs[0]["simulated"]
    assert "Simulated" in recs[0]["note"]


@pytest.mark.parametrize("machine", ["PMP-101", "GBX-501", "FAN-402"])
def test_single_lever_machines_keep_their_point_at_the_same_demand(machine: str) -> None:
    """For these machines the demand fixes the operating point: no invented improvement."""
    spec = SPECS[machine]
    current = OperatingPoint(spec.utilization_target)
    result = optimize(
        spec,
        current,
        start_health=spec.initial_health,
        demand_pct=round(100 * expected_output(spec, current), 1),
        weights=Weights(),
        start=T0,
    )
    assert result["recommend_change"] is False
    assert recommendations(spec, result)[0]["kind"] == "keep"


def test_weights_steer_the_choice() -> None:
    spec = SPECS["MTR-202"]
    current = OperatingPoint(spec.utilization_target)
    kwargs: dict[str, Any] = {
        "start_health": spec.initial_health,
        "demand_pct": round(100 * expected_output(spec, current), 1),
        "start": T0,
    }
    energy = optimize(spec, current, weights=Weights(1, 0, 0, 0), **kwargs)
    pareto_energy = min(c["objectives"]["energy_kw"] for c in energy["pareto"])
    assert energy["best"]["objectives"]["energy_kw"] == pytest.approx(pareto_energy)


def test_impossible_demand_is_reported_not_forced() -> None:
    spec = SPECS["PMP-102"]  # fixed-speed pump: output = load, which tops out at 100 %
    result = optimize(
        spec.model_copy(update={"limits": _tight_limits(spec)}),
        OperatingPoint(80),
        start_health=0.84,
        demand_pct=95,
        weights=Weights(),
        start=T0,
    )
    assert result["status"] == "infeasible"
    assert recommendations(spec, result)[0]["kind"] == "constraint"


def _tight_limits(spec: MachineSpec) -> Any:
    limits = spec.limits.model_dump()
    limits["temperature_c"]["warn_high"] = 40.0
    limits["temperature_c"]["alarm_high"] = 45.0
    return type(spec.limits).model_validate(limits)


def test_pareto_front_helper() -> None:
    from industrialtwin_ml.twin.optimize import Candidate

    def c(*v: float) -> Candidate:
        return Candidate(OperatingPoint(50), dict(zip(OBJECTIVES, v, strict=True)), 50, True, [])

    a, b, d = c(1, 1, 1, 1), c(2, 2, 2, 2), c(0.5, 3, 1, 1)
    assert pareto_front([a, b, d]) == [a, d]


# --- the trained models' view ----------------------------------------------------------------


@pytest.fixture(scope="module")
def predictor() -> Predictor:
    histories = [make_history(f"PMP-{i}", "pump", seed=i, lives=6) for i in (1, 2)]
    return Predictor(train(histories, algorithms=("random_forest",), stride=15))


def test_model_outlook_and_model_risk_in_the_optimiser(predictor: Predictor) -> None:
    spec = SPECS["PMP-101"]
    outlook = model_outlook(predictor, spec, OperatingPoint(72), start_health=0.97, start=T0)
    assert outlook["available"] and 0 <= outlook["failure_risk"] <= 1
    assert outlook["model_version"] == predictor.version
    result = optimize(
        spec,
        OperatingPoint(72),
        start_health=0.97,
        demand_pct=80,
        weights=Weights(),
        start=T0,
        predictor=predictor,
    )
    best = result["best"]
    assert best["outlook"]["available"]
    # Every finalist is scored the same way: by the model, or (if any point is outside its
    # training range) by alarm proximity.
    sources = {c["risk_source"] for c in [*result["finalists"], best, result["baseline"]]}
    assert sources == {result["risk_source"]}
    assert result["risk_source"] in ("failure-risk model", EXTRAPOLATION_SOURCE)
    if not model_in_range(best["outlook"]):
        assert result["risk_source"] == EXTRAPOLATION_SOURCE
        assert best["objectives"]["downtime_risk"] == pytest.approx(
            min(1.0, best["summary"]["limits"]["alarm_proximity"]), abs=1e-4
        )


def test_downtime_risk_ignores_an_extrapolating_model() -> None:
    limits = {"alarm_proximity": 0.4}
    inside = {"available": True, "failure_risk": 0.9, "out_of_range_features": 0.0}
    outside = {**inside, "out_of_range_features": MAX_OUT_OF_RANGE + 0.01}
    assert downtime_risk(inside, limits) == (0.9, "failure-risk model")
    assert downtime_risk(outside, limits) == (0.4, EXTRAPOLATION_SOURCE)
    assert downtime_risk({"available": False}, limits) == (0.4, PROXIMITY_SOURCE)
    # A caller deciding for a whole set overrides the per-point check.
    assert downtime_risk(inside, limits, use_model=False)[0] == 0.4


def test_model_outlook_without_a_model_says_so() -> None:
    out = model_outlook(None, SPECS["PMP-101"], OperatingPoint(72), start_health=1, start=T0)
    assert out == {"available": False, "reason": "no trained model is loaded"}


def test_speed_range_edges_are_exact_percentages() -> None:
    # 0.55 * 100 is 55.00000000000001 in floating point; the published range and the
    # check must agree, so the slider's minimum is accepted.
    vfd = next(m for m in FLEET.machines if m.speed_control == "vfd")
    assert SPEED_PCT_RANGE == (55.0, 100.0)
    assert controls(vfd)["speed_pct"]["min"] == 55.0
    validate(vfd, OperatingPoint(80, speed_pct=55))
    validate(vfd, OperatingPoint(80, speed_pct=100))
    with pytest.raises(TwinInputError):
        validate(vfd, OperatingPoint(80, speed_pct=54.9))
