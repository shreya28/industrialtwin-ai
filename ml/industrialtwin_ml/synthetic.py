"""Small synthetic machine histories for tests and examples (not the simulator).

Lives in which ground-truth health falls at a random rate while sensors respond to it with
noise, separated by maintenance gaps. Deliberately simple and learnable: use it to test the
pipeline, never to judge model quality.
"""

import numpy as np
import pandas as pd

from industrialtwin_ml.data import Limits, MachineHistory

LIMITS: Limits = {
    "temperature_c": {"warn_low": None, "alarm_low": None, "warn_high": 80.0, "alarm_high": 90.0},
    "vibration_mm_s": {"warn_low": None, "alarm_low": None, "warn_high": 3.0, "alarm_high": 4.5},
    "pressure_bar": {"warn_low": 2.0, "alarm_low": 1.5, "warn_high": 6.0, "alarm_high": 7.0},
    "current_a": {"warn_low": None, "alarm_low": None, "warn_high": 40.0, "alarm_high": 45.0},
    "power_kw": {"warn_low": None, "alarm_low": None, "warn_high": 20.0, "alarm_high": 23.0},
    "rpm": {"warn_low": 2000.0, "alarm_low": 1800.0, "warn_high": 3100.0, "alarm_high": 3300.0},
}


def make_life(
    rng: np.random.Generator, start: pd.Timestamp, minutes: int, rate: float
) -> pd.DataFrame:
    t = pd.date_range(start, periods=minutes, freq="1min", tz="UTC")
    health = np.clip(0.95 - rate * np.arange(minutes) / 60.0, 0.1, 1.0)
    wear = 1 - health
    util = np.clip(0.7 + 0.1 * np.sin(np.arange(minutes) / 90) + rng.normal(0, 0.02, minutes), 0, 1)
    frame = pd.DataFrame(
        {
            "temperature_c": 60 + 15 * util + 12 * wear + rng.normal(0, 0.4, minutes),
            "vibration_mm_s": 1.3 * (1 + 2.5 * wear**1.5) + rng.normal(0, 0.05, minutes),
            "pressure_bar": 4.0 * (1 - 0.1 * wear) + rng.normal(0, 0.02, minutes),
            "current_a": 25 + 10 * util + 6 * wear + rng.normal(0, 0.3, minutes),
            "power_kw": 12 + 5 * util + 3 * wear + rng.normal(0, 0.15, minutes),
            "rpm": 2950 + rng.normal(0, 5, minutes),
            "utilization_pct": util * 100,
            "sim_health": health,
            "sim_scenario": None,
        },
        index=pd.DatetimeIndex(t, name="time"),
    )
    failed = health <= 0.35
    if failed.any():  # a life ends at failure (then maintenance)
        frame = frame.iloc[: int(np.argmax(failed)) + 1]
    return frame


# Transient fault signatures (multiplicative / additive changes on top of normal behaviour).
# "mechanical_electrical" is never injected by default: tests use it as an *unseen* pattern.
FAULTS = ("overheating", "pressure_drop", "power_surge", "bearing_wear", "mechanical_electrical")


def inject_fault(
    frame: pd.DataFrame, kind: str, start: int, minutes: int, rng: np.random.Generator
) -> None:
    """Apply a fault to ``frame`` rows [start, start+minutes) in place and label them."""
    end = min(start + minutes, len(frame))
    if end <= start:
        return
    idx = frame.index[start:end]
    ramp = np.linspace(0.3, 1.0, end - start)
    if kind == "overheating":
        frame.loc[idx, "temperature_c"] += 14 * ramp
    elif kind == "pressure_drop":
        frame.loc[idx, "pressure_bar"] *= 0.62
    elif kind == "power_surge":
        frame.loc[idx, "current_a"] *= 1.28
        frame.loc[idx, "power_kw"] *= 1.28
    elif kind == "bearing_wear":
        frame.loc[idx, "vibration_mm_s"] *= 1 + 1.2 * ramp
        frame.loc[idx, "vibration_mm_s"] += rng.normal(0, 0.25, len(idx))
    elif kind == "mechanical_electrical":
        frame.loc[idx, "vibration_mm_s"] *= 1 + 0.9 * ramp
        frame.loc[idx, "current_a"] *= 1 + 0.2 * ramp
        frame.loc[idx, "pressure_bar"] *= 1 + 0.15 * ramp
    else:
        raise ValueError(f"unknown fault {kind}")
    frame.loc[idx, "sim_scenario"] = kind


def make_history(
    machine_id: str,
    machine_type: str,
    seed: int,
    lives: int = 6,
    faults: tuple[str, ...] = (),
    faults_per_life: int = 2,
) -> MachineHistory:
    """``faults``: transient fault kinds to inject at random times (none by default, so
    M4 tests keep their original data)."""
    rng = np.random.default_rng(seed)
    parts = []
    cursor = pd.Timestamp("2026-01-01", tz="UTC")
    for i in range(lives):
        rate = 0.0 if i % 3 == 2 else rng.uniform(0.02, 0.06)  # some lives stay healthy
        life = make_life(rng, cursor, minutes=int(rng.uniform(26, 34) * 60), rate=rate)
        if faults:
            life["sim_scenario"] = life["sim_scenario"].astype(object)
            for _ in range(faults_per_life):
                inject_fault(
                    life,
                    str(rng.choice(faults)),
                    start=int(rng.uniform(120, max(121, len(life) - 120))),
                    minutes=int(rng.uniform(30, 60)),
                    rng=rng,
                )
        parts.append(life)
        cursor = life.index[-1] + pd.Timedelta(hours=2)
    return MachineHistory(
        asset_id=f"uuid-{machine_id}",
        factory_id="TEST",
        machine_id=machine_id,
        machine_type=machine_type,
        limits=LIMITS,
        readings=pd.concat(parts),
    )


def make_live(
    rng: np.random.Generator, start: pd.Timestamp, minutes: int, per_minute: int = 60
) -> pd.DataFrame:
    """A healthy machine reporting ``per_minute`` times a minute (live machines: ~1 Hz).

    Each reading has the same noise as one reading of ``make_life`` (the one-per-minute
    training history), so one reading per minute from here is distributed like training
    data, while a minute *mean* is ~sqrt(per_minute) times less noisy.
    """
    n = minutes * per_minute
    t = pd.date_range(start, periods=n, freq=pd.Timedelta(seconds=60 / per_minute), tz="UTC")
    m = np.arange(n) / per_minute  # elapsed minutes
    util = np.clip(0.7 + 0.1 * np.sin(m / 90) + rng.normal(0, 0.02, n), 0, 1)
    wear = 1 - 0.95
    return pd.DataFrame(
        {
            "temperature_c": 60 + 15 * util + 12 * wear + rng.normal(0, 0.4, n),
            "vibration_mm_s": 1.3 * (1 + 2.5 * wear**1.5) + rng.normal(0, 0.05, n),
            "pressure_bar": 4.0 * (1 - 0.1 * wear) + rng.normal(0, 0.02, n),
            "current_a": 25 + 10 * util + 6 * wear + rng.normal(0, 0.3, n),
            "power_kw": 12 + 5 * util + 3 * wear + rng.normal(0, 0.15, n),
            "rpm": 2950 + rng.normal(0, 5, n),
            "utilization_pct": util * 100,
            "sim_health": 0.95,
            "sim_scenario": None,
        },
        index=pd.DatetimeIndex(t, name="time"),
    )
