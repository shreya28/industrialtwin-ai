"""Reinforcement learning for supervisory control of a simulated machine.

``TwinControlEnv`` wraps ``control.ControlTask`` as a Gymnasium environment; ``train`` fits a
Stable-Baselines3 PPO agent on it; ``export_policy`` copies the actor's weights into a
``control.NumpyPolicy`` so the API can run the agent without PyTorch. The CLI trains one
agent per machine, evaluates it against the conventional baselines on held-out episodes
(same demand profiles and noise for every controller) and writes::

    <out>/<machine_id>/policy.npz   numpy actor weights
    <out>/<machine_id>/report.json  training settings and the measured evaluation

The agent only ever acts on the digital twin; its actions pass through the safety shield
(``control.SafetyShield``) exactly as the baselines' do. Requires the ``rl`` extra.
"""

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
from industrialtwin_common.fleet import MachineSpec, load_fleet
from stable_baselines3 import PPO

from industrialtwin_ml.twin.control import (
    OBS_SIZE,
    ControlTask,
    NumpyPolicy,
    action_to_controls,
    demand_following,
    evaluate_controllers,
    levers,
    nominal,
    paired_difference,
)

POLICY_FILE = "policy.npz"
REPORT_FILE = "report.json"
DEFAULT_TIMESTEPS = 150_000
EVAL_SEEDS = list(range(10_000, 10_020))  # held out: training episodes use other seeds


class TwinControlEnv(gym.Env[np.ndarray, np.ndarray]):
    """One 8-hour shift on the twin per episode; one step per 5-minute control interval."""

    metadata: dict[str, Any] = {"render_modes": []}  # noqa: RUF012 - gymnasium API

    def __init__(self, spec: MachineSpec, seed_offset: int = 0) -> None:
        super().__init__()
        self.machine = spec  # (``spec`` is reserved by gymnasium for the EnvSpec)
        self.n_levers = len(levers(spec))
        self.observation_space = gym.spaces.Box(-5.0, 5.0, shape=(OBS_SIZE,), dtype=np.float32)
        self.action_space = gym.spaces.Box(-1.0, 1.0, shape=(self.n_levers,), dtype=np.float32)
        self._episode = seed_offset
        self.task: ControlTask | None = None

    def reset(
        self, *, seed: int | None = None, options: dict[str, Any] | None = None
    ) -> tuple[np.ndarray, dict[str, Any]]:
        super().reset(seed=seed)
        if seed is not None:
            self._episode = seed
        self.task = ControlTask(self.machine, self._episode)
        self._episode += 1
        return np.clip(self.task.observe(), -5, 5), {}

    def step(self, action: np.ndarray) -> tuple[np.ndarray, float, bool, bool, dict[str, Any]]:
        assert self.task is not None, "call reset() first"
        controls = action_to_controls(self.machine, action, self.task.controls)
        reward, stats = self.task.step(controls)
        done = self.task.done
        info = {"warning_minutes": stats.warning_minutes, "output": stats.output}
        return np.clip(self.task.observe(), -5, 5), float(reward), done, False, info


def train(spec: MachineSpec, timesteps: int = DEFAULT_TIMESTEPS, seed: int = 0) -> PPO:
    env = TwinControlEnv(spec, seed_offset=seed * 1_000_000)
    model = PPO(
        "MlpPolicy",
        env,
        n_steps=96 * 8,  # 8 shifts per update
        batch_size=96,
        gamma=0.97,
        learning_rate=3e-4,
        ent_coef=0.0,
        seed=seed,
        verbose=0,
        device="cpu",
    )
    model.learn(total_timesteps=timesteps)
    return model


def export_policy(model: PPO) -> NumpyPolicy:
    """The deterministic actor (policy MLP + action head) as numpy arrays."""
    import torch

    layers = [m for m in model.policy.mlp_extractor.policy_net if isinstance(m, torch.nn.Linear)]
    if any(
        not isinstance(m, torch.nn.Linear | torch.nn.Tanh)
        for m in model.policy.mlp_extractor.policy_net
    ):
        raise ValueError("only tanh MLP policies can be exported")
    head = model.policy.action_net
    assert isinstance(head, torch.nn.Linear)
    layers.append(head)
    return NumpyPolicy(
        [layer.weight.detach().cpu().numpy().astype(np.float32) for layer in layers],
        [layer.bias.detach().cpu().numpy().astype(np.float32) for layer in layers],
    )


def evaluate(spec: MachineSpec, policy: NumpyPolicy, seeds: list[int]) -> dict[str, Any]:
    evaluation = evaluate_controllers(
        spec,
        {"rl": policy.controller(), "demand_following": demand_following(), "nominal": nominal()},
        seeds,
    )
    comparisons = {
        baseline: {
            m: paired_difference(evaluation, "rl", baseline, m)
            for m in ("energy_kwh", "demand_served_pct", "mean_stress", "warning_minutes", "reward")
        }
        for baseline in ("demand_following", "nominal")
    }
    return {
        "episodes": evaluation["episodes"],
        "seeds": seeds,
        "summary": evaluation["summary"],
        "rl_minus_baseline": comparisons,
        # One example episode per controller, for charts.
        "example": {name: runs[0]["trace"] for name, runs in evaluation["runs"].items()},
    }


def train_machine(
    spec: MachineSpec, out: Path, timesteps: int, seed: int, eval_seeds: list[int]
) -> dict[str, Any]:
    started = time.monotonic()
    model = train(spec, timesteps, seed)
    train_s = time.monotonic() - started
    policy = export_policy(model)
    target = out / spec.machine_id
    target.mkdir(parents=True, exist_ok=True)
    policy.save(target / POLICY_FILE)
    report = {
        "machine_id": spec.machine_id,
        "machine_type": spec.machine_type,
        "levers": list(levers(spec)),
        "algorithm": "PPO (Stable-Baselines3, MlpPolicy, tanh 64x64)",
        "timesteps": timesteps,
        "seed": seed,
        "train_seconds": round(train_s, 1),
        "trained_at": datetime.now(UTC).isoformat(),
        "evaluation": evaluate(spec, policy, eval_seeds),
        "simulated": True,
        "note": (
            "Trained and evaluated on the digital twin only (simulated demand profiles and "
            "physics). These are simulation results, not field measurements."
        ),
    }
    (target / REPORT_FILE).write_text(json.dumps(report, indent=1))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--fleet", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="e.g. <MODEL_DIR>/rl")
    parser.add_argument("--machines", nargs="*", help="machine ids (default: all)")
    parser.add_argument("--timesteps", type=int, default=DEFAULT_TIMESTEPS)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--eval-episodes", type=int, default=len(EVAL_SEEDS))
    args = parser.parse_args()
    fleet = load_fleet(args.fleet)
    specs = [m for m in fleet.machines if not args.machines or m.machine_id in args.machines]
    for spec in specs:
        report = train_machine(
            spec, args.out, args.timesteps, args.seed, EVAL_SEEDS[: args.eval_episodes]
        )
        s = report["evaluation"]["summary"]
        line = ", ".join(
            f"{name}: {v['energy_kwh']['mean']:.1f} kWh / {v['demand_served_pct']['mean']:.1f} % "
            f"served / {v['warning_minutes']['mean']:.1f} warn-min"
            for name, v in s.items()
        )
        print(f"{spec.machine_id} ({report['train_seconds']} s): {line}", flush=True)


if __name__ == "__main__":
    main()
