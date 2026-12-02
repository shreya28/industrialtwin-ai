"""Simulator control endpoints, with a fake MQTT connection standing in for the broker."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from industrialtwin_common.messages import (
    CommandResult,
    SimulatorCommand,
    SimulatorStatus,
)
from pydantic import TypeAdapter

from app.telemetry.runtime import TelemetryRuntime


@pytest.fixture
def client(db_client: AsyncClient) -> AsyncClient:
    """Milestone 8: these routes need a signed-in platform administrator."""
    return db_client


STATUS_TOPIC = "industrialtwin/TEST-PLANT/simulator/status"
_commands: TypeAdapter[SimulatorCommand] = TypeAdapter(SimulatorCommand)


def status(**overrides: Any) -> SimulatorStatus:
    base: dict[str, Any] = {
        "online": True,
        "factory_id": "TEST-PLANT",
        "running": False,
        "updated_at": datetime.now(UTC),
    }
    return SimulatorStatus.model_validate({**base, **overrides})


class FakeSimulatorLink:
    """Accepts published commands and answers like the simulator would (or not at all)."""

    def __init__(self, runtime: TelemetryRuntime, respond: Callable[[Any], CommandResult | None]):
        self.runtime = runtime
        self.respond = respond
        self.connected = True
        self.published: list[tuple[str, Any]] = []

    async def publish(
        self, topic: str, payload: bytes, *, qos: int = 1, retain: bool = False
    ) -> None:
        command = _commands.validate_json(payload)
        self.published.append((topic, command))
        result = self.respond(command)
        if result is not None:
            reply = status(running=command.action == "start", last_command=result)
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(
                    self.runtime.simulator.handle_status(STATUS_TOPIC, reply.to_json())
                )
            )


@pytest.fixture
async def link(fresh_runtime: TelemetryRuntime) -> FakeSimulatorLink:
    fake = FakeSimulatorLink(
        fresh_runtime, lambda c: CommandResult(command_id=c.command_id, ok=True)
    )
    fresh_runtime.mqtt = fake  # type: ignore[assignment]
    fresh_runtime.simulator.mqtt = fake  # type: ignore[assignment]
    fresh_runtime.simulator.timeout_s = 0.3
    await fresh_runtime.simulator.handle_status(STATUS_TOPIC, status().to_json())
    return fake


async def test_status_before_simulator_reports(client: AsyncClient) -> None:
    body = (await client.get("/api/v1/simulator/status")).json()
    assert body == {"mqtt_connected": False, "received_at": None, "status": None}
    assert (await client.post("/api/v1/simulator/start")).status_code == 503


async def test_start_is_confirmed_by_simulator(
    client: AsyncClient, link: FakeSimulatorLink
) -> None:
    resp = await client.post("/api/v1/simulator/start")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"]["running"] is True
    [(topic, command)] = link.published
    assert topic == "industrialtwin/TEST-PLANT/simulator/command"
    assert command.action == "start"


async def test_commands_are_translated(client: AsyncClient, link: FakeSimulatorLink) -> None:
    assert (await client.post("/api/v1/simulator/stop")).status_code == 200
    resp = await client.post(
        "/api/v1/simulator/configure",
        json={"publish_interval_s": 0.5, "time_scale": 30, "enabled_machines": ["pmp-1"]},
    )
    assert resp.status_code == 200
    resp = await client.post(
        "/api/v1/simulator/machines/pmp-1/scenario",
        json={"scenario": "bearing_wear", "intensity": 2},
    )
    assert resp.status_code == 200
    assert (await client.post("/api/v1/simulator/machines/PMP-1/reset")).status_code == 200

    actions = [c for _, c in link.published]
    assert [c.action for c in actions] == ["stop", "configure", "scenario", "reset"]
    assert actions[1].enabled_machines == ["PMP-1"] and actions[1].time_scale == 30
    assert (actions[2].machine_id, actions[2].scenario.value, actions[2].intensity) == (
        "PMP-1",
        "bearing_wear",
        2,
    )


async def test_validation_happens_before_sending(
    client: AsyncClient, link: FakeSimulatorLink
) -> None:
    for path, body in [
        ("/api/v1/simulator/configure", {}),
        ("/api/v1/simulator/configure", {"publish_interval_s": 0.01}),
        ("/api/v1/simulator/machines/PMP-1/scenario", {"scenario": "meteor"}),
        ("/api/v1/simulator/machines/PMP-1/scenario", {"scenario": "overheating", "intensity": 9}),
        ("/api/v1/simulator/machines/bad id/reset", None),
    ]:
        assert (await client.post(path, json=body)).status_code in (404, 422), path
    assert link.published == []


async def test_rejection_and_timeout(client: AsyncClient, link: FakeSimulatorLink) -> None:
    link.respond = lambda c: CommandResult(
        command_id=c.command_id, ok=False, error="unknown machine 'X-1'"
    )
    resp = await client.post("/api/v1/simulator/machines/X-1/reset")
    assert resp.status_code == 422
    assert "X-1" in resp.json()["detail"]

    link.respond = lambda c: None  # simulator never answers
    assert (await client.post("/api/v1/simulator/start")).status_code == 504


async def test_offline_simulator_is_unavailable(
    client: AsyncClient, link: FakeSimulatorLink, fresh_runtime: TelemetryRuntime
) -> None:
    await fresh_runtime.simulator.handle_status(STATUS_TOPIC, status(online=False).to_json())
    assert (await client.post("/api/v1/simulator/start")).status_code == 503
    body = (await client.get("/api/v1/simulator/status")).json()
    assert body["status"]["online"] is False
