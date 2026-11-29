import pytest

from app.models import MachineState
from app.telemetry.state import Limit, evaluate

TEMP = Limit(warn_high=80, alarm_high=100)  # degraded band starts at 75
PRESSURE = Limit(alarm_low=2, warn_low=3, warn_high=7, alarm_high=8)  # low band ends at 3.25


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (60, MachineState.NORMAL),
        (74.9, MachineState.NORMAL),
        (75, MachineState.DEGRADED),
        (80, MachineState.WARNING),
        (99.9, MachineState.WARNING),
        (100, MachineState.CRITICAL),
    ],
)
def test_high_side_bands(value: float, expected: MachineState) -> None:
    assert evaluate({"temperature_c": value}, {"temperature_c": TEMP}).state is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (5, MachineState.NORMAL),
        (3.3, MachineState.NORMAL),
        (3.25, MachineState.DEGRADED),
        (3, MachineState.WARNING),
        (2, MachineState.CRITICAL),
        (6.8, MachineState.DEGRADED),  # high side: band starts at 7 - 0.25 * (8 - 7)
    ],
)
def test_low_side_bands(value: float, expected: MachineState) -> None:
    assert evaluate({"pressure_bar": value}, {"pressure_bar": PRESSURE}).state is expected


def test_worst_metric_wins_and_reasons_are_ordered() -> None:
    result = evaluate(
        {"temperature_c": 85, "pressure_bar": 1.5},
        {"temperature_c": TEMP, "pressure_bar": PRESSURE},
    )
    assert result.state is MachineState.CRITICAL
    assert result.reasons[0].startswith("pressure_bar 1.5 ≤ alarm 2")
    assert result.reasons[1].startswith("temperature_c 85 ≥ warning 80")


def test_missing_sensor_value_is_a_warning() -> None:
    result = evaluate({"temperature_c": 60, "rpm": None}, {"temperature_c": TEMP})
    assert result.state is MachineState.WARNING
    assert result.reasons == ("rpm: no data from sensor",)


def test_metrics_without_limits_are_ignored() -> None:
    assert evaluate({"utilization_pct": 100}, {}).state is MachineState.NORMAL


def test_warning_only_limits_have_no_degraded_band() -> None:
    lim = {"current_a": Limit(warn_high=30)}
    assert evaluate({"current_a": 29.9}, lim).state is MachineState.NORMAL
    assert evaluate({"current_a": 30}, lim).state is MachineState.WARNING
