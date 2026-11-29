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


def make_history(machine_id: str, machine_type: str, seed: int, lives: int = 6) -> MachineHistory:
    rng = np.random.default_rng(seed)
    parts = []
    cursor = pd.Timestamp("2026-01-01", tz="UTC")
    for i in range(lives):
        rate = 0.0 if i % 3 == 2 else rng.uniform(0.02, 0.06)  # some lives stay healthy
        life = make_life(rng, cursor, minutes=int(rng.uniform(26, 34) * 60), rate=rate)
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
