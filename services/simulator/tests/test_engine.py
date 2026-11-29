from datetime import UTC, datetime

from industrialtwin_common.messages import (
    ConfigureCommand,
    ResetCommand,
    Scenario,
    ScenarioCommand,
    StartCommand,
    StopCommand,
    TelemetryMessage,
)
from industrialtwin_common.topics import telemetry_topic

from industrialtwin_sim.engine import Simulator
from industrialtwin_sim.fleet import load_fleet


def sim() -> Simulator:
    return Simulator(load_fleet(), publish_interval_s=1, time_scale=1, seed=1)


def test_publishes_only_while_running() -> None:
    s = sim()
    assert s.tick() == []
    assert s.apply(StartCommand()).ok
    messages = s.tick()
    assert len(messages) == 10
    assert s.apply(StopCommand()).ok
    assert s.tick() == []


def test_messages_are_valid_and_sequenced() -> None:
    s = sim()
    s.apply(StartCommand())
    now = datetime(2026, 1, 1, tzinfo=UTC)
    first, second = s.tick(now), s.tick(now)
    for m in first:
        # Round-trips through the wire format and builds a valid topic.
        assert TelemetryMessage.model_validate_json(m.to_json()) == m
        assert telemetry_topic(m.factory_id, m.machine_id).endswith(f"/{m.machine_id}/telemetry")
        assert m.sim is not None and m.sim.scenario is None
    assert [m.seq for m in second] == [m.seq + 1 for m in first]
    assert len({m.message_id for m in first + second}) == 20


def test_configure_selects_machines_and_speed() -> None:
    s = sim()
    s.apply(StartCommand())
    result = s.apply(
        ConfigureCommand(enabled_machines=["PMP-101", "FAN-402"], publish_interval_s=0.5)
    )
    assert result.ok
    assert sorted(m.machine_id for m in s.tick()) == ["FAN-402", "PMP-101"]
    assert s.publish_interval_s == 0.5

    bad = s.apply(ConfigureCommand(enabled_machines=["NOPE-1"]))
    assert not bad.ok and "NOPE-1" in (bad.error or "")
    assert s.last_command == bad


def test_scenario_and_reset_via_commands() -> None:
    s = sim()
    s.apply(StartCommand())
    assert s.apply(ScenarioCommand(machine_id="CMP-301", scenario=Scenario.COMM_FAILURE)).ok
    assert "CMP-301" not in {m.machine_id for m in s.tick()}

    status = {m.machine_id: m for m in s.status().machines}
    assert status["CMP-301"].scenario is Scenario.COMM_FAILURE

    assert s.apply(ResetCommand(machine_id="CMP-301")).ok
    assert "CMP-301" in {m.machine_id for m in s.tick()}
    assert not s.apply(ResetCommand(machine_id="GHOST")).ok


def test_scenario_labels_travel_with_telemetry() -> None:
    s = sim()
    s.apply(StartCommand())
    s.apply(ScenarioCommand(machine_id="PMP-101", scenario=Scenario.OVERHEATING, intensity=2))
    labelled = {m.machine_id: m.sim for m in s.tick() if m.sim}
    assert labelled["PMP-101"].scenario is Scenario.OVERHEATING
    assert labelled["PMP-102"].scenario is None


def test_status_reports_configuration() -> None:
    s = sim()
    s.apply(StartCommand())
    s.apply(ConfigureCommand(time_scale=60))
    status = s.status()
    assert status.running and status.online and status.time_scale == 60
    assert status.started_at is not None
    assert len(status.machines) == 10
    assert not s.status(online=False).online
