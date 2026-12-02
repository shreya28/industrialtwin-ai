"""Supervisory control on the twin: safety shield, baselines, the RL environment, PPO
training and the numpy export of the trained policy (milestone 6)."""

from pathlib import Path

import numpy as np
import pytest
from industrialtwin_common.fleet import load_fleet

from industrialtwin_ml.twin.control import (
    LOAD_RANGE,
    MAX_LOAD_CHANGE,
    MAX_SPEED_CHANGE,
    ControlTask,
    NumpyPolicy,
    SafetyShield,
    action_to_controls,
    demand_following,
    evaluate_controllers,
    levers,
    nominal,
    paired_difference,
    run_episode,
)

FLEET = load_fleet(Path(__file__).resolve().parents[2] / "services/simulator/fleet.json")
SPECS = {m.machine_id: m for m in FLEET.machines}


def test_levers_follow_the_drive_and_load_type() -> None:
    assert levers(SPECS["PMP-101"]) == ("speed",)  # centrifugal on a VFD
    assert levers(SPECS["CMP-302"]) == ("load", "speed")
    assert levers(SPECS["GBX-501"]) == ("load",)  # fixed speed


def test_shield_clamps_rate_limits_and_blocks_increases_near_warning() -> None:
    spec = SPECS["CMP-302"]
    shield = SafetyShield(spec)
    # Range clamp and rate limit.
    load, speed = shield.apply((150.0, 120.0), (50.0, 70.0), {})
    assert load == 50.0 + MAX_LOAD_CHANGE and speed == 70.0 + MAX_SPEED_CHANGE
    assert shield.interventions == 1
    # Within the guard band of the temperature warning limit: no increase allowed...
    hot = {"temperature_c": spec.limits.temperature_c.warn_high or 0.0}
    load, speed = shield.apply((58.0, 75.0), (50.0, 70.0), hot)
    assert (load, speed) == (50.0, 70.0)
    # ...but a decrease is.
    load, speed = shield.apply((45.0, 65.0), (50.0, 70.0), hot)
    assert (load, speed) == (45.0, 65.0)
    # A request inside every limit passes unchanged and is not counted.
    before = shield.interventions
    assert shield.apply((55.0, 72.0), (50.0, 70.0), {}) == (55.0, 72.0)
    assert shield.interventions == before


def test_action_mapping_covers_the_twin_ranges() -> None:
    spec = SPECS["CMP-302"]
    assert action_to_controls(spec, np.array([-1.0, -1.0]), (50.0, 70.0)) == (LOAD_RANGE[0], 55.0)
    assert action_to_controls(spec, np.array([1.0, 1.0]), (50.0, 70.0)) == (LOAD_RANGE[1], 100.0)
    # Fixed-speed machine: no speed; pump on a VFD: load kept as it is.
    assert action_to_controls(SPECS["GBX-501"], np.array([0.0]), (50.0, None))[1] is None
    assert action_to_controls(SPECS["PMP-101"], np.array([1.0]), (63.0, 80.0)) == (63.0, 100.0)


def test_episodes_are_deterministic_and_paired() -> None:
    spec = SPECS["MTR-202"]
    a = run_episode(spec, demand_following(), seed=3)
    b = run_episode(spec, demand_following(), seed=3)
    assert a["energy_kwh"] == b["energy_kwh"] and a["trace"] == b["trace"]
    # Same seed: every controller sees the same demand profile.
    c = run_episode(spec, nominal(), seed=3)
    assert [r["demand"] for r in a["trace"]] == [r["demand"] for r in c["trace"]]


def test_demand_following_uses_less_energy_than_nominal_on_a_vfd_pump() -> None:
    """The affinity law: following the demand with speed must save energy on a VFD pump
    while still serving (almost) all of it."""
    ev = evaluate_controllers(
        SPECS["PMP-101"], {"follow": demand_following(), "nominal": nominal()}, [1, 2, 3]
    )
    s = ev["summary"]
    assert s["follow"]["energy_kwh"]["mean"] < 0.8 * s["nominal"]["energy_kwh"]["mean"]
    assert s["follow"]["demand_served_pct"]["mean"] > 99
    diff = paired_difference(ev, "follow", "nominal", "energy_kwh")
    assert diff["mean"] < 0 and diff["ci95"][1] < 0


def test_numpy_policy_round_trips(tmp_path: Path) -> None:
    rng = np.random.default_rng(0)
    policy = NumpyPolicy(
        [rng.normal(size=(4, 9)).astype(np.float32), rng.normal(size=(2, 4)).astype(np.float32)],
        [np.zeros(4, np.float32), np.zeros(2, np.float32)],
    )
    policy.save(tmp_path / "p.npz")
    loaded = NumpyPolicy.load(tmp_path / "p.npz")
    obs = ControlTask(SPECS["CMP-302"], 1).observe()
    assert np.array_equal(policy.act(obs), loaded.act(obs))
    assert np.all(np.abs(loaded.act(obs)) <= 1)


# --- RL (needs the ``rl`` extra) ----------------------------------------------------------------

rl = pytest.importorskip("industrialtwin_ml.twin.rl", exc_type=ImportError)


def test_env_follows_the_gymnasium_api() -> None:
    from gymnasium.utils.env_checker import check_env

    env = rl.TwinControlEnv(SPECS["CMP-302"])
    check_env(env, skip_render_check=True)
    obs, _ = env.reset(seed=1)
    steps, done = 0, False
    while not done:
        obs, reward, done, truncated, _ = env.step(env.action_space.sample())
        assert env.observation_space.contains(obs) and np.isfinite(reward) and not truncated
        steps += 1
    assert steps == 96  # 8 h of 5-minute control intervals


def test_ppo_trains_and_the_numpy_export_matches_sb3(tmp_path: Path) -> None:
    spec = SPECS["PMP-101"]
    model = rl.train(spec, timesteps=1_536, seed=0)
    policy = rl.export_policy(model)
    env = rl.TwinControlEnv(spec)
    obs, _ = env.reset(seed=5)
    for _ in range(20):
        sb3, _ = model.predict(obs, deterministic=True)
        assert np.allclose(policy.act(obs), sb3, atol=1e-5)
        obs, *_ = env.step(sb3)
    # The report carries measured comparisons against both baselines.
    report = rl.train_machine(spec, tmp_path, timesteps=768, seed=0, eval_seeds=[1, 2])
    assert (tmp_path / "PMP-101" / rl.POLICY_FILE).exists()
    assert set(report["evaluation"]["summary"]) == {"rl", "demand_following", "nominal"}
    assert report["simulated"] is True
    cmp = report["evaluation"]["rl_minus_baseline"]["demand_following"]["energy_kwh"]
    assert len(cmp["ci95"]) == 2
