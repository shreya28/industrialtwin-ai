"""Physically motivated machine model.

Readings are derived from a small set of hidden state variables, so they move together the
way real machine data does, instead of being independent random numbers:

    utilization ──► speed (VFD) ──► shaft power ──► electrical input ──► current
         │                │              │                  │
         │                ├─► vibration  └─► heat ──────────┴──► temperature (thermal lag)
         │                └─► pressure (affinity laws / lube pump)
    health (degrades over time) ──► efficiency loss, extra friction heat, vibration

Every update uses exact discretisations (exponentials), so it stays stable for any time step:
a 1 s tick at 600x time-scale is a 10-minute step.

Shared by the simulator (live telemetry, historian) and the digital twin's what-if engine
(``industrialtwin_ml.twin``), so both use one model. The what-if controls (``load_target``,
``speed_setpoint``, ``ambient_c``) are None by default, which leaves the simulator's
behaviour unchanged.
"""

import math
import random
from dataclasses import dataclass, field

from industrialtwin_common.fleet import MachineSpec
from industrialtwin_common.messages import Metrics, Scenario

SQRT3 = math.sqrt(3)

# Seconds of simulated time for each scenario to reach full effect. Effects then persist
# until the machine is reset — faults don't heal themselves.
SCENARIO_RAMP_S: dict[Scenario, float] = {
    Scenario.OVERHEATING: 900,  # cooling fails over 15 min
    Scenario.BEARING_WEAR: 1_800,  # wear develops over 30 min
    Scenario.PRESSURE_DROP: 15,  # sudden: leak / loss of prime
    Scenario.POWER_SURGE: 120,
    Scenario.COMM_FAILURE: 0,
    Scenario.DEGRADATION: 3_600,  # whole-machine decline over 1 h
    Scenario.SENSOR_DISCONNECT: 0,
}

NATURAL_HEALTH_DECAY_PER_S = 2e-7  # ~1.7 % per simulated day
HEALTH_FLOOR = 0.1
RPM_TIME_CONSTANT_S = 5.0
UTILIZATION_REVERSION_PER_S = 1 / 120  # utilisation drifts back to target over ~2 min

DISCONNECTABLE = ("temperature_c", "vibration_mm_s", "pressure_bar", "current_a", "rpm")


@dataclass
class ActiveScenario:
    scenario: Scenario
    intensity: float
    elapsed_s: float = 0.0
    metric: str | None = None  # sensor that dropped out, for SENSOR_DISCONNECT

    @property
    def progress(self) -> float:
        ramp = SCENARIO_RAMP_S[self.scenario]
        return 1.0 if ramp <= 0 else min(1.0, self.elapsed_s / ramp)


def _lag(current: float, target: float, dt: float, tau: float) -> float:
    """First-order lag, exact for any dt."""
    return target + (current - target) * math.exp(-dt / tau)


@dataclass
class MachineModel:
    spec: MachineSpec
    rng: random.Random
    enabled: bool = True
    seq: int = 0
    scenario: ActiveScenario | None = None
    health: float = field(init=False)
    utilization: float = field(init=False)
    rpm: float = field(init=False)
    temperature: float = field(init=False)
    # What-if controls (digital twin). None = the machine's own operating profile.
    load_target: float | None = None  # utilisation target, %
    speed_setpoint: float | None = None  # VFD speed command, fraction of rated rpm
    ambient_c: float | None = None  # cooling-air / ambient temperature

    def __post_init__(self) -> None:
        self.reset()

    # --- control --------------------------------------------------------------------------

    def reset(self) -> None:
        """Return to the machine's initial condition at steady state."""
        self.scenario = None
        self.health = self.spec.initial_health
        self.utilization = (
            self.spec.utilization_target if self.load_target is None else self.load_target
        )
        self.rpm = self._target_rpm()
        self.temperature = self._target_temperature(self._input_power_kw())

    def inject(self, scenario: Scenario, intensity: float) -> None:
        metric = self.rng.choice(DISCONNECTABLE) if scenario is Scenario.SENSOR_DISCONNECT else None
        self.scenario = ActiveScenario(scenario, intensity, metric=metric)

    @property
    def reporting(self) -> bool:
        return self.enabled and not self._active(Scenario.COMM_FAILURE)

    # --- dynamics -------------------------------------------------------------------------

    def _active(self, scenario: Scenario) -> float:
        """Effect strength (0..intensity) of ``scenario`` if it is the active one."""
        s = self.scenario
        return s.intensity * s.progress if s is not None and s.scenario is scenario else 0.0

    def target_rpm(self) -> float:
        """Steady-state shaft speed for the current controls (no noise, no lag)."""
        return self._target_rpm()

    def _target_rpm(self) -> float:
        rated = self.spec.rated_rpm
        if self.spec.speed_control == "vfd" and self.speed_setpoint is not None:
            return rated * self.speed_setpoint
        if self.spec.speed_control == "vfd":
            return rated * (0.55 + 0.45 * self.utilization / 100)
        return rated * (1 - 0.01 * self.utilization / 100)  # induction-motor slip

    def _shaft_power_kw(self) -> float:
        spec = self.spec
        speed = self.rpm / spec.rated_rpm
        load = self.utilization / 100
        if spec.affinity_load:
            power = spec.rated_power_kw * speed**3
            if spec.speed_control == "fixed":  # throttled flow
                power *= 0.45 + 0.55 * load
        else:
            power = spec.rated_power_kw * (0.2 + 0.8 * load) * speed

        wear = self._active(Scenario.BEARING_WEAR)
        power *= 1 + 0.3 * (1 - self.health) + 0.1 * wear  # friction and losses
        power *= 1 + 0.9 * self._active(Scenario.POWER_SURGE)
        if spec.machine_type in ("pump", "compressor", "fan"):
            power *= 1 - 0.3 * min(1.0, self._active(Scenario.PRESSURE_DROP))  # less work done
        return power

    def _input_power_kw(self) -> float:
        efficiency = self.spec.efficiency * (1 - 0.08 * (1 - self.health))
        return self._shaft_power_kw() / efficiency

    def _target_temperature(self, input_kw: float) -> float:
        spec = self.spec
        rated_input = spec.rated_power_kw / spec.efficiency
        load_ratio = max(0.0, input_kw / rated_input)
        cooling_loss = 1 + 1.5 * self._active(Scenario.OVERHEATING)
        friction = 8 * self._active(Scenario.BEARING_WEAR) + 6 * (1 - self.health)
        rise = spec.full_load_temp_rise_c * math.pow(load_ratio, 1.2) * cooling_loss
        ambient = spec.ambient_c if self.ambient_c is None else self.ambient_c
        return ambient + rise + friction

    def _step_utilization(self, dt: float) -> None:
        spec = self.spec
        theta = UTILIZATION_REVERSION_PER_S
        decay = math.exp(-theta * dt)
        # Exact Ornstein-Uhlenbeck update; volatility is the long-run standard deviation.
        noise = spec.utilization_volatility * math.sqrt(1 - decay**2) * self.rng.gauss(0, 1)
        target = spec.utilization_target if self.load_target is None else self.load_target
        self.utilization = min(
            100.0, max(5.0, target + (self.utilization - target) * decay + noise)
        )

    def step(self, dt: float) -> Metrics | None:
        """Advance ``dt`` simulated seconds. Returns the reading, or None if not reporting."""
        spec = self.spec
        if self.scenario is not None:
            self.scenario.elapsed_s += dt

        decline = NATURAL_HEALTH_DECAY_PER_S + 0.6 * self._active(Scenario.DEGRADATION) / 3_600
        decline += 0.2 * self._active(Scenario.BEARING_WEAR) / 1_800
        self.health = max(HEALTH_FLOOR, self.health - decline * dt)

        self._step_utilization(dt)
        self.rpm = _lag(self.rpm, self._target_rpm(), dt, RPM_TIME_CONSTANT_S)
        speed = self.rpm / spec.rated_rpm

        input_kw = self._input_power_kw()
        self.temperature = _lag(
            self.temperature,
            self._target_temperature(input_kw),
            dt,
            spec.thermal_time_constant_s,
        )

        wear = self._active(Scenario.BEARING_WEAR)
        cavitation = self._active(Scenario.PRESSURE_DROP) if spec.machine_type == "pump" else 0.0
        vibration = (
            spec.base_vibration_mm_s
            * speed**2
            * (1 + 2.5 * (1 - self.health) ** 1.5)
            * (1 + 4 * wear**1.5)
            + 1.5 * cavitation * spec.base_vibration_mm_s
        )

        load = self.utilization / 100
        if spec.machine_type in ("pump", "fan"):
            pressure = spec.rated_pressure_bar * speed**2 * (1.1 - 0.1 * load)
        elif spec.machine_type == "compressor":
            pressure = spec.rated_pressure_bar * (0.92 + 0.08 * load)
        else:  # lube oil pump driven from the shaft
            pressure = spec.rated_pressure_bar * (0.85 + 0.15 * speed)
        pressure *= 1 - 0.1 * (1 - self.health)
        pressure *= 1 - 0.55 * min(1.0, self._active(Scenario.PRESSURE_DROP))

        current = input_kw * 1_000 / (SQRT3 * spec.voltage_v * spec.power_factor)

        g = self.rng.gauss
        values: dict[str, float | None] = {
            "temperature_c": round(self.temperature + g(0, 0.15), 2),
            "vibration_mm_s": round(max(0.0, vibration * math.exp(g(0, 0.05))), 3),
            "pressure_bar": round(max(0.0, pressure * (1 + g(0, 0.005))), 4),
            "current_a": round(max(0.0, current * (1 + g(0, 0.01))), 2),
            "power_kw": round(max(0.0, input_kw * (1 + g(0, 0.01))), 3),
            "rpm": round(max(0.0, self.rpm + g(0, 0.002 * spec.rated_rpm)), 1),
            "utilization_pct": round(self.utilization, 2),
        }
        if self.scenario is not None and self.scenario.scenario is Scenario.SENSOR_DISCONNECT:
            values[self.scenario.metric or "temperature_c"] = None

        self.seq += 1
        if not self.reporting:
            return None
        return Metrics.model_validate(values)
