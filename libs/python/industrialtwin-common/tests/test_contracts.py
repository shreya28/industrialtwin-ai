import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import TypeAdapter, ValidationError

from industrialtwin_common.messages import (
    ConfigureCommand,
    Metrics,
    ScenarioCommand,
    SimulatorCommand,
    TelemetryMessage,
)
from industrialtwin_common.topics import (
    TopicError,
    parse_simulator_status_topic,
    parse_telemetry_topic,
    simulator_status_topic,
    telemetry_topic,
)


def _msg(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "schema": "industrialtwin.telemetry.v1",
        "message_id": str(uuid.uuid4()),
        "factory_id": "PLANT-A",
        "machine_id": "PMP-101",
        "timestamp": datetime.now(UTC).isoformat(),
        "seq": 1,
        "metrics": {"temperature_c": 55.2, "rpm": 2950, "utilization_pct": 71},
    }
    return {**base, **overrides}


def test_topics_round_trip() -> None:
    topic = telemetry_topic("PLANT-A", "PMP-101")
    assert topic == "industrialtwin/PLANT-A/PMP-101/telemetry"
    parsed = parse_telemetry_topic(topic)
    assert (parsed.factory_id, parsed.machine_id) == ("PLANT-A", "PMP-101")
    assert parse_simulator_status_topic(simulator_status_topic("PLANT-A")) == "PLANT-A"


@pytest.mark.parametrize(
    "topic",
    [
        "industrialtwin/PLANT-A/PMP-101/status",
        "industrialtwin/PLANT-A/telemetry",
        "other/PLANT-A/PMP-101/telemetry",
        "industrialtwin/plant-a/PMP-101/telemetry",  # ids are upper-case
        "industrialtwin/PLANT-A/+/telemetry",
    ],
)
def test_rejects_malformed_topics(topic: str) -> None:
    with pytest.raises(TopicError):
        parse_telemetry_topic(topic)


def test_reserved_and_wildcard_ids_cannot_build_topics() -> None:
    for factory, machine in (("PLANT-A", "SIMULATOR"), ("PLANT/A", "X"), ("PLANT-A", "#")):
        with pytest.raises(TopicError):
            telemetry_topic(factory, machine)


def test_telemetry_parses_and_normalises_to_utc() -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    msg = TelemetryMessage.model_validate_json(
        TelemetryMessage.model_validate(
            _msg(timestamp=datetime(2026, 1, 1, 12, 0, tzinfo=ist).isoformat())
        ).to_json()
    )
    assert msg.timestamp == datetime(2026, 1, 1, 6, 30, tzinfo=UTC)
    assert msg.metrics.temperature_c == 55.2
    assert msg.metrics.pressure_bar is None  # missing sensor values are allowed


@pytest.mark.parametrize(
    "bad",
    [
        {"timestamp": "2026-01-01T00:00:00"},  # naive
        {"timestamp": (datetime.now(UTC) + timedelta(hours=1)).isoformat()},
        {"schema": "industrialtwin.telemetry.v2"},
        {"seq": -1},
        {"machine_id": "pmp 101"},
        {"metrics": {"temperature_c": 1_000}},  # physically implausible
        {"metrics": {"vibration_mm_s": -1}},
        {"metrics": {"rpm": "fast"}},
        {"metrics": {"unknown_metric": 1}},
        {"extra_field": True},
    ],
)
def test_telemetry_rejects_invalid(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TelemetryMessage.model_validate(_msg(**bad))


def test_nan_is_rejected_from_json() -> None:
    with pytest.raises(ValidationError):
        Metrics.model_validate_json('{"temperature_c": NaN}')


def test_command_union_dispatches_on_action() -> None:
    adapter: TypeAdapter[SimulatorCommand] = TypeAdapter(SimulatorCommand)
    cmd = adapter.validate_python(
        {"action": "scenario", "machine_id": "PMP-101", "scenario": "overheating"}
    )
    assert isinstance(cmd, ScenarioCommand)
    assert cmd.intensity == 1.0

    with pytest.raises(ValidationError):
        adapter.validate_python({"action": "scenario", "machine_id": "X", "scenario": "lava"})
    with pytest.raises(ValidationError):
        adapter.validate_python({"action": "explode"})
    with pytest.raises(ValidationError):
        ConfigureCommand()  # needs at least one setting
    with pytest.raises(ValidationError):
        ConfigureCommand(publish_interval_s=0.01)
