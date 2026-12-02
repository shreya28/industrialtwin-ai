"""Sensor-frequency alignment: one-minute aggregation, temporal alignment, leakage, and the
high-frequency path for rapid faults."""

import numpy as np
import pandas as pd
import pytest

from industrialtwin_ml.config import METRICS
from industrialtwin_ml.data import to_minutely
from industrialtwin_ml.features import build_features, normalize
from industrialtwin_ml.highfreq import BASELINE_MINUTES, transient_check
from industrialtwin_ml.minutes import MINUTE_COLUMNS, STATS, aggregate_minutes
from industrialtwin_ml.synthetic import LIMITS, make_life, make_live

T0 = pd.Timestamp("2026-12-01 10:00", tz="UTC")


def _raw(times: list[str], values: list[float]) -> pd.DataFrame:
    index = pd.DatetimeIndex([T0 + pd.Timedelta(t) for t in times], name="time")
    frame = pd.DataFrame({m: 1.0 for m in METRICS}, index=index)
    frame["temperature_c"] = values
    return frame


# --- schema and statistics -----------------------------------------------------------------


def test_schema() -> None:
    assert len(MINUTE_COLUMNS) == len(set(MINUTE_COLUMNS))
    for m in METRICS:
        assert m in MINUTE_COLUMNS and all(f"{m}__{s}" in MINUTE_COLUMNS for s in STATS)
    assert not any("sim_" in c for c in MINUTE_COLUMNS if c not in ("sim_health", "sim_scenario"))


def test_statistics_of_one_minute() -> None:
    raw = _raw(["0s", "20s", "40s", "59s"], [10.0, 12.0, 11.0, 13.0])
    row = aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=5)).iloc[0]
    assert row["n_readings"] == 4
    assert row["temperature_c"] == 13.0  # last reading
    assert row["temperature_c__mean"] == pytest.approx(11.5)
    assert (row["temperature_c__min"], row["temperature_c__max"]) == (10.0, 13.0)
    assert row["temperature_c__std"] == pytest.approx(np.std([10, 12, 11, 13], ddof=1))
    assert row["temperature_c__roc"] == pytest.approx((13 - 10) / (59 / 60))  # per minute


def test_a_single_reading_minute_has_no_within_minute_statistics() -> None:
    row = aggregate_minutes(_raw(["30s"], [7.0]), until=T0 + pd.Timedelta(minutes=5)).iloc[0]
    assert row["temperature_c"] == row["temperature_c__mean"] == row["temperature_c__min"] == 7.0
    assert np.isnan(row["temperature_c__std"]) and np.isnan(row["temperature_c__roc"])


def test_last_reading_skips_missing_values() -> None:
    raw = _raw(["0s", "30s"], [5.0, np.nan])
    assert (
        aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=5)).iloc[0]["temperature_c"] == 5.0
    )


# --- temporal alignment ----------------------------------------------------------------------


def test_minutes_are_half_open_utc_buckets_and_nothing_is_counted_twice() -> None:
    raw = _raw(["0s", "59.999s", "60s", "119s", "120s"], [1, 2, 3, 4, 5])
    out = aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=10))
    assert list(out.index) == [T0, T0 + pd.Timedelta(minutes=1), T0 + pd.Timedelta(minutes=2)]
    assert list(out["n_readings"]) == [2, 2, 1]
    assert out["n_readings"].sum() == len(raw)
    assert list(out["temperature_c"]) == [2, 4, 5]


def test_only_complete_minutes_are_returned() -> None:
    raw = _raw(["0s", "61s", "95s"], [1, 2, 3])
    # "now" is 10:01:40: the minute 10:01 is still in progress and must not be used.
    out = aggregate_minutes(raw, until=T0 + pd.Timedelta(seconds=100))
    assert list(out.index) == [T0]


def test_since_is_floored_to_its_minute() -> None:
    raw = _raw(["10s", "50s", "70s"], [1, 2, 3])
    out = aggregate_minutes(
        raw, since=T0 + pd.Timedelta(seconds=30), until=T0 + pd.Timedelta(minutes=5)
    )
    assert out.iloc[0]["n_readings"] == 2  # the whole first minute, not a partial one


def test_non_utc_input_aligns_to_utc_minutes() -> None:
    raw = _raw(["0s", "30s"], [1, 2])
    raw.index = pd.DatetimeIndex(raw.index).tz_convert("Asia/Kolkata")  # +05:30
    out = aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=5))
    assert list(out.index) == [T0] and str(pd.DatetimeIndex(out.index).tz) == "UTC"


# --- no leakage ------------------------------------------------------------------------------


def test_aggregates_and_features_never_use_later_readings() -> None:
    rng = np.random.default_rng(0)
    raw = make_live(rng, T0, 120)
    until = T0 + pd.Timedelta(minutes=121)
    before = aggregate_minutes(raw, until=until)
    cut = T0 + pd.Timedelta(minutes=80)
    tampered = raw.copy()
    tampered.loc[tampered.index >= cut, list(METRICS)] *= 3  # change everything from the cut on
    after = aggregate_minutes(tampered, until=until)
    earlier = before.index < cut
    pd.testing.assert_frame_equal(before[earlier], after[earlier])
    f_before = build_features(normalize(to_minutely(before), LIMITS), "pump")
    f_after = build_features(normalize(to_minutely(after), LIMITS), "pump")
    pd.testing.assert_frame_equal(f_before[f_before.index < cut], f_after[f_after.index < cut])


# --- training / inference match --------------------------------------------------------------


def test_model_input_is_the_same_definition_for_raw_and_aggregated_data() -> None:
    raw = make_live(np.random.default_rng(1), T0, 30)
    minutes = aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=31))
    pd.testing.assert_frame_equal(
        to_minutely(raw)[list(METRICS)],
        to_minutely(minutes)[list(METRICS)],
        check_freq=False,
        check_names=False,
    )


def test_one_value_per_minute_removes_the_sampling_rate_skew() -> None:
    """Training history: one reading/min. Live: 60/min. The last reading of each live minute
    has the training history's noise; the minute mean is ~sqrt(60) times quieter."""
    rng = np.random.default_rng(2)
    history = make_life(rng, T0, 600, rate=0.0)  # one reading per minute
    live = aggregate_minutes(make_live(rng, T0, 600), until=T0 + pd.Timedelta(minutes=601))

    def noise(series: pd.Series) -> float:  # detrended minute-to-minute noise
        return float(series.diff().std())

    train_noise = noise(history["pressure_bar"])
    assert noise(live["pressure_bar"]) == pytest.approx(train_noise, rel=0.15)
    assert noise(live["pressure_bar__mean"]) < train_noise / 4


# --- high-frequency path --------------------------------------------------------------------


def _live_minutes(seed: int, minutes: int = 120) -> tuple[pd.DataFrame, pd.DataFrame]:
    raw = make_live(np.random.default_rng(seed), T0, minutes)
    return raw, aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=minutes + 1))


def test_a_rapid_pressure_dip_is_not_hidden_by_minute_aggregation() -> None:
    raw, _ = _live_minutes(3)
    dip_start = T0 + pd.Timedelta(minutes=119, seconds=20)
    dip = (raw.index >= dip_start) & (raw.index < dip_start + pd.Timedelta(seconds=15))
    faulty = raw.copy()
    faulty.loc[dip, "pressure_bar"] *= 0.6  # 15-second loss of prime
    minutes = aggregate_minutes(faulty, until=T0 + pd.Timedelta(minutes=121))
    last = minutes.iloc[-1]
    normal = aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=121)).iloc[-1]
    # Minute level: the last reading is untouched, the mean moves only a little...
    assert last["pressure_bar"] == normal["pressure_bar"]
    assert abs(last["pressure_bar__mean"] / normal["pressure_bar__mean"] - 1) < 0.12
    # ...but the minute minimum keeps the dip, and the high-frequency path flags it.
    result = transient_check(minutes, LIMITS)
    assert result["active"] and result["flagged"]
    assert result["sensors"][0]["sensor"] == "pressure_bar"
    assert result["severity"] in ("warning", "critical")


@pytest.mark.parametrize("seed", range(10))
def test_high_frequency_path_stays_quiet_on_normal_data(seed: int) -> None:
    _, minutes = _live_minutes(100 + seed)
    assert transient_check(minutes, LIMITS)["flagged"] is False


def test_high_frequency_path_is_inactive_without_high_frequency_data() -> None:
    history = make_life(np.random.default_rng(4), T0, 200, rate=0.0)  # one reading per minute
    minutes = aggregate_minutes(history, until=T0 + pd.Timedelta(minutes=201))
    result = transient_check(minutes, LIMITS)
    assert result["active"] is False and "high-frequency" in result["reason"]
    _, short = _live_minutes(5, minutes=BASELINE_MINUTES - 10)
    assert transient_check(short, LIMITS)["active"] is False


def test_an_earlier_transient_does_not_raise_the_baseline_enough_to_hide_a_new_one() -> None:
    raw, _ = _live_minutes(6)
    for minute in (40, 119):  # one transient in the baseline window, one now
        start = T0 + pd.Timedelta(minutes=minute, seconds=10)
        mask = (raw.index >= start) & (raw.index < start + pd.Timedelta(seconds=10))
        raw.loc[mask, "current_a"] *= 1.5
    minutes = aggregate_minutes(raw, until=T0 + pd.Timedelta(minutes=121))
    result = transient_check(minutes, LIMITS)
    assert result["flagged"] and result["sensors"][0]["sensor"] == "current_a"
