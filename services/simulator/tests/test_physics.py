import math
import random
from typing import Any

import pytest
from industrialtwin_common.messages import Metrics, Scenario
from industrialtwin_common.physics import MachineModel

from industrialtwin_sim.fleet import MachineSpec, load_fleet

FLEET = load_fleet()
SPECS = {m.machine_id: m for m in FLEET.machines}
MINUTE, HOUR = 60.0, 3600.0


def run(model: MachineModel, seconds: float, dt: float = 10) -> list[Metrics]:
    out: list[Metrics] = []
    for _ in range(int(seconds / dt)):
        r = model.step(dt)
        if r is not None:
            out.append(r)
    return out


def mean(readings: list[Metrics], field: str) -> float:
    values: list[float] = [getattr(r, field) for r in readings if getattr(r, field) is not None]
    return sum(values) / len(values)


def beyond_warning(spec: MachineSpec, reading: Metrics) -> list[str]:
    """Metrics at or past a warning limit (same rule the API applies)."""
    hits: list[str] = []
    for name, lim in spec.limits.model_dump().items():
        v = getattr(reading, name)
        if v is None:
            continue
        if (lim["warn_high"] is not None and v >= lim["warn_high"]) or (
            lim["warn_low"] is not None and v <= lim["warn_low"]
        ):
            hits.append(name)
    return hits


def steady(spec: MachineSpec, **changes: Any) -> MachineModel:
    """Model with no utilisation noise, so cause and effect can be compared."""
    return MachineModel(
        spec.model_copy(update={"utilization_volatility": 0, **changes}), random.Random(7)
    )


def test_fleet_has_ten_distinct_machines_of_every_type() -> None:
    assert len(FLEET.machines) == 10
    assert {m.machine_type for m in FLEET.machines} == {
        "pump",
        "motor",
        "compressor",
        "fan",
        "gearbox",
    }
    assert len({m.initial_health for m in FLEET.machines}) > 3


@pytest.mark.parametrize("machine_id", ["PMP-101", "MTR-201", "CMP-301"])
def test_higher_utilization_raises_power_current_and_temperature(machine_id: str) -> None:
    light = run(steady(SPECS[machine_id], utilization_target=35), 3 * HOUR)[-60:]
    heavy = run(steady(SPECS[machine_id], utilization_target=90), 3 * HOUR)[-60:]
    for field in ("power_kw", "current_a", "temperature_c"):
        assert mean(heavy, field) > mean(light, field) * 1.05, field


def test_speed_drives_power_on_vfd_pump_by_affinity_law() -> None:
    spec = SPECS["PMP-101"]  # VFD: utilisation sets speed
    slow = run(steady(spec, utilization_target=30), HOUR)[-30:]
    fast = run(steady(spec, utilization_target=90), HOUR)[-30:]
    speed_ratio = mean(fast, "rpm") / mean(slow, "rpm")
    power_ratio = mean(fast, "power_kw") / mean(slow, "power_kw")
    assert speed_ratio > 1.2
    assert power_ratio == pytest.approx(speed_ratio**3, rel=0.05)


def test_current_follows_electrical_power() -> None:
    spec = SPECS["MTR-202"]
    for r in run(MachineModel(spec, random.Random(1)), HOUR):
        assert r.power_kw is not None and r.current_a is not None
        expected = r.power_kw * 1000 / (math.sqrt(3) * spec.voltage_v * spec.power_factor)
        assert r.current_a == pytest.approx(expected, rel=0.06)


def test_temperature_lags_load_changes() -> None:
    model = steady(SPECS["MTR-201"], utilization_target=30)
    run(model, 3 * HOUR)
    model.spec = model.spec.model_copy(update={"utilization_target": 95})
    model.utilization = 95
    first = run(model, 60, dt=10)
    later = run(model, 3 * HOUR)
    # Rises gradually (thermal time constant), not in one step.
    start, after_1min, settled = (
        first[0].temperature_c,
        first[-1].temperature_c,
        later[-1].temperature_c,
    )
    assert start is not None and after_1min is not None and settled is not None
    assert after_1min - start < 0.3 * (settled - start)


def test_healthy_machines_stay_within_limits() -> None:
    for spec in FLEET.machines:
        if spec.initial_health < 0.9:
            continue
        for r in run(MachineModel(spec, random.Random(3)), 6 * HOUR):
            assert beyond_warning(spec, r) == [], (spec.machine_id, r)


SCENARIO_SIGNATURE = {
    Scenario.OVERHEATING: "temperature_c",
    Scenario.BEARING_WEAR: "vibration_mm_s",
    Scenario.PRESSURE_DROP: "pressure_bar",
    Scenario.POWER_SURGE: "power_kw",
    Scenario.DEGRADATION: "vibration_mm_s",
}


@pytest.mark.parametrize("scenario", list(SCENARIO_SIGNATURE))
@pytest.mark.parametrize("machine_id", sorted(SPECS))
def test_every_scenario_pushes_every_machine_past_a_warning_limit(
    scenario: Scenario, machine_id: str
) -> None:
    spec = SPECS[machine_id]
    model = MachineModel(spec, random.Random(11))
    baseline = run(model, 30 * MINUTE)[-20:]
    model.inject(scenario, 1.0)
    after = run(model, 2 * HOUR)[-20:]

    assert beyond_warning(spec, after[-1]), f"{machine_id} still normal after {scenario}"
    signature = SCENARIO_SIGNATURE[scenario]
    moved = mean(after, signature) / mean(baseline, signature)
    assert (moved < 0.7) if scenario is Scenario.PRESSURE_DROP else (moved > 1.1), signature


def test_pressure_drop_is_sudden_but_overheating_is_gradual() -> None:
    spec = SPECS["PMP-101"]
    drop = MachineModel(spec, random.Random(5))
    run(drop, 10 * MINUTE)
    drop.inject(Scenario.PRESSURE_DROP, 1.0)
    # Sudden: past the limit within seconds (pumps also cavitate, raising vibration).
    assert "pressure_bar" in beyond_warning(spec, run(drop, 30, dt=5)[-1])

    heat = MachineModel(spec, random.Random(5))
    run(heat, 10 * MINUTE)
    heat.inject(Scenario.OVERHEATING, 1.0)
    assert beyond_warning(spec, run(heat, 30, dt=5)[-1]) == []
    assert "temperature_c" in beyond_warning(spec, run(heat, HOUR)[-1])


def test_degradation_lowers_health_monotonically_and_reset_restores() -> None:
    model = MachineModel(SPECS["GBX-501"], random.Random(2))
    model.inject(Scenario.DEGRADATION, 1.0)
    healths = []
    for _ in range(6):
        run(model, 10 * MINUTE)
        healths.append(model.health)
    assert healths == sorted(healths, reverse=True)
    # The effect ramps in over the first hour, so health falls ~0.3 in that hour.
    assert healths[-1] < SPECS["GBX-501"].initial_health - 0.25

    model.reset()
    assert model.health == SPECS["GBX-501"].initial_health
    assert model.scenario is None
    assert beyond_warning(model.spec, run(model, 10 * MINUTE)[-1]) == []


def test_comm_failure_silences_machine_until_reset() -> None:
    model = MachineModel(SPECS["FAN-401"], random.Random(4))
    model.inject(Scenario.COMM_FAILURE, 1.0)
    assert run(model, 5 * MINUTE) == []
    model.reset()
    assert len(run(model, MINUTE)) == 6


def test_sensor_disconnect_drops_exactly_one_metric() -> None:
    model = MachineModel(SPECS["CMP-301"], random.Random(9))
    model.inject(Scenario.SENSOR_DISCONNECT, 1.0)
    for r in run(model, 5 * MINUTE):
        missing = [k for k, v in r.model_dump().items() if v is None]
        assert missing == [model.scenario.metric] if model.scenario else False


def test_stable_for_large_time_steps() -> None:
    """600x time-scale makes 10-minute steps; values must stay physical (Metrics validates)."""
    for spec in FLEET.machines:
        model = MachineModel(spec, random.Random(6))
        model.inject(Scenario.POWER_SURGE, 3.0)
        assert len(run(model, 7 * 24 * HOUR, dt=600)) == 7 * 24 * 6


def test_same_seed_same_readings() -> None:
    a = run(MachineModel(SPECS["PMP-102"], random.Random(42)), HOUR)
    b = run(MachineModel(SPECS["PMP-102"], random.Random(42)), HOUR)
    assert a == b
