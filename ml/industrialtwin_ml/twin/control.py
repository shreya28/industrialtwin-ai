"""Supervisory control of a simulated machine: the task the RL agent learns, its safety
shield, the conventional baselines it is compared with, and the shared episode runner.

The task: over an 8-hour shift, a process asks the machine for a varying output (a demand
profile). Every 5 minutes a controller sets the operating controls (load and, on VFD
machines, speed). It should meet the demand with as little energy and mechanical / thermal
stress as possible, and never let readings reach their warning limits.

Everything runs on the digital twin. A controller's output only ever changes the twin's
controls; there is no path from here to a physical machine.

This module needs only numpy, so the API can run trained policies without PyTorch:
``rl.py`` trains with Stable-Baselines3 and exports the policy weights to ``NumpyPolicy``.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from industrialtwin_common.fleet import MachineSpec
from industrialtwin_common.physics import MachineModel

from industrialtwin_ml.twin.outcomes import rated_reference
from industrialtwin_ml.twin.whatif import (
    LOAD_RANGE,
    SPEED_RANGE,
    OperatingPoint,
    expected_output,
    output_fraction,
)

CONTROL_INTERVAL_MIN = 5
EPISODE_MIN = 8 * 60
STEP_S = 10.0
MAX_LOAD_CHANGE = 10.0  # percentage points per control interval (shield rate limit)
MAX_SPEED_CHANGE = 10.0  # % of rated per control interval
GUARD_FRACTION = 0.25  # shield acts once a reading is within 25 % of warn-to-alarm span of warn
DEMAND_SEGMENT_MIN = (30, 120)
OBS_SIZE = 9

# Reward weights (per control interval). Unmet demand dominates: a controller may not buy
# energy savings by under-delivering. Warning-limit time is penalised on top of the shield.
W_ENERGY = 1.0
W_STRESS = 0.3
W_SHORTFALL = 10.0
W_WARNING = 2.0

Controls = tuple[float, float | None]  # (load %, speed % of rated or None)


def levers(spec: MachineSpec) -> tuple[str, ...]:
    """The controls that change the outcome for this machine (see ``optimize.grid``)."""
    if spec.speed_control != "vfd":
        return ("load",)
    if spec.affinity_load:
        return ("speed",)
    return ("load", "speed")


def demand_range(spec: MachineSpec) -> tuple[float, float]:
    """Output fractions the machine can deliver, with margin, for demand profiles."""
    lo_ctl = OperatingPoint(
        LOAD_RANGE[0], SPEED_RANGE[0] * 100 if spec.speed_control == "vfd" else None
    )
    hi_ctl = OperatingPoint(
        LOAD_RANGE[1], SPEED_RANGE[1] * 100 if spec.speed_control == "vfd" else None
    )
    lo, hi = expected_output(spec, lo_ctl), expected_output(spec, hi_ctl)
    return lo + 0.1 * (hi - lo), lo + 0.75 * (hi - lo)


def demand_profile(spec: MachineSpec, rng: np.random.Generator) -> np.ndarray:
    """Demand (output fraction) for every control interval of an episode."""
    lo, hi = demand_range(spec)
    steps = EPISODE_MIN // CONTROL_INTERVAL_MIN
    out = np.empty(steps)
    i = 0
    while i < steps:
        length = int(rng.integers(*DEMAND_SEGMENT_MIN)) // CONTROL_INTERVAL_MIN
        out[i : i + max(1, length)] = rng.uniform(lo, hi)
        i += max(1, length)
    return out


@dataclass
class SafetyShield:
    """Constrains every requested control change before it reaches the twin.

    1. Clamp to the twin's allowed ranges (no overspeed, load within limits).
    2. Rate limit: at most ``MAX_LOAD_CHANGE`` / ``MAX_SPEED_CHANGE`` per interval.
    3. Guard: if temperature or vibration came within ``GUARD_FRACTION`` of the warning
       limit in the last interval, load and speed may not increase.
    """

    spec: MachineSpec
    interventions: int = 0

    def guard_levels(self) -> dict[str, float]:
        out = {}
        for m in ("temperature_c", "vibration_mm_s"):
            lim = getattr(self.spec.limits, m)
            if lim.warn_high is not None and lim.alarm_high is not None:
                out[m] = lim.warn_high - GUARD_FRACTION * (lim.alarm_high - lim.warn_high)
        return out

    def apply(
        self, requested: Controls, previous: Controls, last_max: dict[str, float]
    ) -> Controls:
        load, speed = requested
        prev_load, prev_speed = previous
        new_load = float(np.clip(load, *LOAD_RANGE))
        new_speed = (
            None
            if speed is None
            else float(np.clip(speed, SPEED_RANGE[0] * 100, SPEED_RANGE[1] * 100))
        )
        new_load = float(
            np.clip(new_load, prev_load - MAX_LOAD_CHANGE, prev_load + MAX_LOAD_CHANGE)
        )
        if new_speed is not None and prev_speed is not None:
            new_speed = float(
                np.clip(new_speed, prev_speed - MAX_SPEED_CHANGE, prev_speed + MAX_SPEED_CHANGE)
            )
        near = any(last_max.get(m, -np.inf) >= level for m, level in self.guard_levels().items())
        if near:
            new_load = min(new_load, prev_load)
            if new_speed is not None and prev_speed is not None:
                new_speed = min(new_speed, prev_speed)
        changed = abs(new_load - load) > 1e-6 or (
            speed is not None and new_speed is not None and abs(new_speed - speed) > 1e-6
        )
        self.interventions += int(changed)
        return new_load, new_speed


@dataclass
class IntervalStats:
    output: float
    power_kw: float
    max_temperature: float
    max_vibration: float
    warning_minutes: int
    alarm_minutes: int
    stress: float


@dataclass
class ControlTask:
    """One episode on the twin. ``observe`` gives the controller's observation vector."""

    spec: MachineSpec
    seed: int
    start_health: float | None = None
    shield: SafetyShield = field(init=False)
    demand: np.ndarray = field(init=False)
    step_index: int = 0

    def __post_init__(self) -> None:
        rng = np.random.default_rng(self.seed)
        self.demand = demand_profile(self.spec, rng)
        health = self.start_health if self.start_health is not None else self.spec.initial_health
        self.model = MachineModel(
            self.spec.model_copy(update={"initial_health": health}),
            random.Random(self.seed),  # noqa: S311 - simulation noise, not security
        )
        self.controls: Controls = (
            self.spec.utilization_target,
            (0.55 + 0.45 * self.spec.utilization_target / 100) * 100
            if self.spec.speed_control == "vfd"
            else None,
        )
        self._set(self.controls)
        self.model.reset()
        self.shield = SafetyShield(self.spec)
        self.t_ref, self.v_ref = rated_reference(self.spec)
        self.rated_input = self.spec.rated_power_kw / self.spec.efficiency
        self.last = IntervalStats(
            output=expected_output(self.spec, OperatingPoint(*self.controls)),
            power_kw=0.0,
            max_temperature=self.model.temperature,
            max_vibration=0.0,
            warning_minutes=0,
            alarm_minutes=0,
            stress=0.0,
        )

    @property
    def steps(self) -> int:
        return len(self.demand)

    @property
    def done(self) -> bool:
        return self.step_index >= self.steps

    def _set(self, controls: Controls) -> None:
        self.model.load_target = controls[0]
        self.model.speed_setpoint = None if controls[1] is None else controls[1] / 100

    def _norm(self, metric: str, value: float) -> float:
        lim = getattr(self.spec.limits, metric)
        warn, alarm = lim.warn_high, lim.alarm_high
        span = alarm - warn
        return float((value - (warn - 2 * span)) / (3 * span))

    def observe(self) -> np.ndarray:
        d = self.demand[min(self.step_index, self.steps - 1)]
        load, speed = self.controls
        return np.array(
            [
                d,
                self.last.output,
                load / 100,
                (speed or 100.0) / 100,
                self._norm("temperature_c", self.last.max_temperature),
                self._norm("vibration_mm_s", self.last.max_vibration)
                if self.last.max_vibration
                else 0.0,
                self.last.power_kw / self.rated_input,
                self.model.health,
                max(0.0, d - self.last.output),
            ],
            dtype=np.float32,
        )

    def step(self, requested: Controls) -> tuple[float, IntervalStats]:
        """Apply the (shielded) controls for one interval; returns (reward, stats)."""
        demand = float(self.demand[self.step_index])
        self.controls = self.shield.apply(
            requested,
            self.controls,
            {"temperature_c": self.last.max_temperature, "vibration_mm_s": self.last.max_vibration},
        )
        self._set(self.controls)
        lim = self.spec.limits
        outputs, powers, temps, vibs = [], [], [], []
        warn_min = alarm_min = 0
        per_min = round(60 / STEP_S)
        for _ in range(CONTROL_INTERVAL_MIN):
            reading = None
            for _ in range(per_min):
                reading = self.model.step(STEP_S)
                outputs.append(output_fraction(self.spec, self.model.utilization, self.model.rpm))
            if reading is None:
                continue
            t, v = float(reading.temperature_c or 0), float(reading.vibration_mm_s or 0)
            temps.append(t)
            vibs.append(v)
            powers.append(float(reading.power_kw or 0))
            over_warn = t >= (lim.temperature_c.warn_high or np.inf) or v >= (
                lim.vibration_mm_s.warn_high or np.inf
            )
            over_alarm = t >= (lim.temperature_c.alarm_high or np.inf) or v >= (
                lim.vibration_mm_s.alarm_high or np.inf
            )
            warn_min += int(over_warn)
            alarm_min += int(over_alarm)
        temp_arr, vib_arr = np.array(temps), np.array(vibs)
        stress = float(
            0.5 * np.mean(np.exp2((temp_arr - self.t_ref) / 10))
            + 0.5 * np.mean((vib_arr / self.v_ref) ** 2)
        )
        self.last = IntervalStats(
            output=float(np.mean(outputs)),
            power_kw=float(np.mean(powers)),
            max_temperature=float(temp_arr.max()),
            max_vibration=float(vib_arr.max()),
            warning_minutes=warn_min,
            alarm_minutes=alarm_min,
            stress=stress,
        )
        shortfall = max(0.0, demand - self.last.output)
        reward = -(
            W_ENERGY * self.last.power_kw / self.rated_input
            + W_STRESS * stress
            + W_SHORTFALL * shortfall
            + W_WARNING * warn_min / CONTROL_INTERVAL_MIN
        )
        self.step_index += 1
        return reward, self.last


# --- controllers -------------------------------------------------------------------------------

Controller = Callable[[ControlTask], Controls]


def _curve_speed(load: float) -> float:
    return (0.55 + 0.45 * load / 100) * 100


def _solve(fn: Callable[[float], float], target: float, lo: float, hi: float) -> float:
    """Smallest x in [lo, hi] with fn(x) >= target (fn increasing); hi if unreachable."""
    if fn(hi) < target:
        return hi
    for _ in range(30):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if fn(mid) >= target else (mid, hi)
    return hi


def demand_following(headroom: float = 0.02, feedback: float = 1.0) -> Controller:
    """Conventional control: follow the demand (plus a small headroom, plus a proportional
    correction for the shortfall in the last interval) with the drive's standard
    load-following speed curve (VFD) or the load alone (fixed speed)."""

    def control(task: ControlTask) -> Controls:
        spec = task.spec
        demand = float(task.demand[task.step_index])
        previous = float(task.demand[task.step_index - 1]) if task.step_index else demand
        correction = feedback * max(0.0, previous - task.last.output) if task.step_index else 0.0
        target = demand * (1 + headroom) + correction
        if spec.speed_control != "vfd":
            load = _solve(lambda u: expected_output(spec, OperatingPoint(u)), target, *LOAD_RANGE)
            return load, None
        load = _solve(
            lambda u: expected_output(spec, OperatingPoint(u, _curve_speed(u))), target, *LOAD_RANGE
        )
        return load, _curve_speed(load)

    return control


def nominal() -> Controller:
    """Run at the machine's usual operating profile regardless of demand (no optimisation)."""

    def control(task: ControlTask) -> Controls:
        u = task.spec.utilization_target
        return u, _curve_speed(u) if task.spec.speed_control == "vfd" else None

    return control


def action_to_controls(spec: MachineSpec, action: np.ndarray, current: Controls) -> Controls:
    """Map a policy action in [-1, 1]^k (one entry per lever) to controls."""
    a = np.clip(np.asarray(action, dtype=float).ravel(), -1, 1)
    names = levers(spec)
    values = dict(zip(names, a, strict=True))
    load, speed = current
    if "load" in values:
        load = LOAD_RANGE[0] + (values["load"] + 1) / 2 * (LOAD_RANGE[1] - LOAD_RANGE[0])
    if "speed" in values:
        lo, hi = (r * 100 for r in SPEED_RANGE)
        speed = round(float(lo + (values["speed"] + 1) / 2 * (hi - lo)), 6)
    load = round(float(load), 6)
    return load, None if spec.speed_control != "vfd" else speed


@dataclass
class NumpyPolicy:
    """A trained Stable-Baselines3 PPO actor (tanh MLP) evaluated with numpy:
    deterministic action = clip(mean, -1, 1). Exported by ``rl.export_policy``."""

    weights: list[np.ndarray]
    biases: list[np.ndarray]

    @classmethod
    def load(cls, path: Path) -> "NumpyPolicy":
        data = np.load(path)
        n = int(data["n_layers"])
        return cls([data[f"w{i}"] for i in range(n)], [data[f"b{i}"] for i in range(n)])

    def save(self, path: Path) -> None:
        arrays: dict[str, Any] = {"n_layers": np.array(len(self.weights))}
        for i, (w, b) in enumerate(zip(self.weights, self.biases, strict=True)):
            arrays[f"w{i}"], arrays[f"b{i}"] = w, b
        np.savez(path, **arrays)

    def act(self, obs: np.ndarray) -> np.ndarray:
        x = np.asarray(obs, dtype=np.float32)
        for i, (w, b) in enumerate(zip(self.weights, self.biases, strict=True)):
            x = x @ w.T + b
            if i < len(self.weights) - 1:
                x = np.tanh(x)
        return np.clip(x, -1, 1)

    def controller(self) -> Controller:
        def control(task: ControlTask) -> Controls:
            return action_to_controls(task.spec, self.act(task.observe()), task.controls)

        return control


# --- evaluation --------------------------------------------------------------------------------


def run_episode(
    spec: MachineSpec, controller: Controller, seed: int, start_health: float | None = None
) -> dict[str, Any]:
    task = ControlTask(spec, seed, start_health)
    total_reward = energy = unmet = served = demanded = stress = 0.0
    warn = alarm = 0
    trace = []
    hours = CONTROL_INTERVAL_MIN / 60
    while not task.done:
        demand = float(task.demand[task.step_index])
        reward, stats = task.step(controller(task))
        total_reward += reward
        energy += stats.power_kw * hours
        demanded += demand * hours
        served += min(demand, stats.output) * hours
        unmet += max(0.0, demand - stats.output) * hours
        warn += stats.warning_minutes
        alarm += stats.alarm_minutes
        stress += stats.stress
        load, speed = task.controls
        trace.append(
            {
                "minute": task.step_index * CONTROL_INTERVAL_MIN,
                "demand": round(demand, 4),
                "output": round(stats.output, 4),
                "load_pct": round(load, 2),
                "speed_pct": None if speed is None else round(speed, 2),
                "power_kw": round(stats.power_kw, 3),
                "max_temperature_c": round(stats.max_temperature, 2),
                "max_vibration_mm_s": round(stats.max_vibration, 3),
            }
        )
    return {
        "seed": seed,
        "reward": total_reward,
        "energy_kwh": energy,
        "demand_served_pct": 100 * served / demanded if demanded else 100.0,
        "unmet_output_h": unmet,
        "warning_minutes": warn,
        "alarm_minutes": alarm,
        "mean_stress": stress / task.steps,
        "shield_interventions": task.shield.interventions,
        "trace": trace,
    }


METRICS = (
    "reward",
    "energy_kwh",
    "demand_served_pct",
    "unmet_output_h",
    "warning_minutes",
    "alarm_minutes",
    "mean_stress",
    "shield_interventions",
)


def evaluate_controllers(
    spec: MachineSpec, controllers: dict[str, Controller], seeds: list[int]
) -> dict[str, Any]:
    """Every controller on the same episodes (same demand profiles and noise: paired)."""
    runs = {name: [run_episode(spec, c, s) for s in seeds] for name, c in controllers.items()}
    summary = {
        name: {
            m: {
                "mean": round(float(np.mean([r[m] for r in rs])), 4),
                "std": round(float(np.std([r[m] for r in rs])), 4),
            }
            for m in METRICS
        }
        for name, rs in runs.items()
    }
    return {"episodes": len(seeds), "seeds": seeds, "summary": summary, "runs": runs}


def paired_difference(evaluation: dict[str, Any], a: str, b: str, metric: str) -> dict[str, Any]:
    """Mean and 95 % interval (normal approximation) of a - b over the paired episodes."""
    diffs = np.array(
        [
            ra[metric] - rb[metric]
            for ra, rb in zip(evaluation["runs"][a], evaluation["runs"][b], strict=True)
        ]
    )
    mean = float(diffs.mean())
    base = float(np.mean([r[metric] for r in evaluation["runs"][b]]))
    if len(diffs) > 1:
        half = 1.96 * float(diffs.std(ddof=1)) / np.sqrt(len(diffs))
        ci: list[float] | None = [round(mean - half, 4), round(mean + half, 4)]
    else:
        ci = None
    return {
        "mean": round(mean, 4),
        "ci95": ci,
        # Relative to the baseline's magnitude (reward is negative), None when it is zero.
        "pct_of_baseline": round(100 * mean / abs(base), 2) if base else None,
    }


__all__ = [
    "CONTROL_INTERVAL_MIN",
    "LOAD_RANGE",
    "MAX_LOAD_CHANGE",
    "MAX_SPEED_CHANGE",
    "OBS_SIZE",
    "ControlTask",
    "NumpyPolicy",
    "SafetyShield",
    "action_to_controls",
    "demand_following",
    "evaluate_controllers",
    "levers",
    "nominal",
    "paired_difference",
    "run_episode",
]
