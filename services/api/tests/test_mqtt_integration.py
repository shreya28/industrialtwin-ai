"""End to end over a real MQTT broker (amqtt, in-process): publish -> ingest -> database ->
WebSocket hub, plus the simulator command/acknowledge round trip."""

import asyncio
import contextlib
import json
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime

import pytest
from amqtt.broker import Broker
from httpx import AsyncClient
from industrialtwin_common.messages import (
    CommandResult,
    SimulatorCommand,
    SimulatorStatus,
)
from industrialtwin_common.mqtt import MqttService, MqttSettings
from pydantic import TypeAdapter
from sqlalchemy import func, select

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.main import app
from app.models import MachineReading
from app.telemetry.runtime import TelemetryRuntime
from tests.telemetry_helpers import FACTORY, message, register_test_fleet, topic


@pytest.fixture
def client(db_client: AsyncClient) -> AsyncClient:
    """Milestone 8: these routes need a signed-in platform administrator."""
    return db_client


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture
async def broker() -> AsyncIterator[int]:
    port = _free_port()
    b = Broker(
        {
            "listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{port}"}},
            "plugins": {
                "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True}
            },
        }
    )
    await b.start()
    yield port
    await b.shutdown()


async def _eventually(check: Callable[[], Awaitable[bool]], limit_s: float = 5.0) -> None:
    """Poll ``check`` until it passes (test helper; production code uses events)."""
    async with asyncio.timeout(limit_s):
        while not await check():  # noqa: ASYNC110
            await asyncio.sleep(0.05)


async def test_telemetry_over_mqtt_reaches_database_and_websocket_hub(
    db_client: AsyncClient, broker: int
) -> None:
    await register_test_fleet()
    settings = get_settings().model_copy(
        update={"mqtt_enabled": True, "mqtt_port": broker, "ingest_flush_interval_s": 0.05}
    )
    runtime = TelemetryRuntime(settings)
    app.state.telemetry = runtime
    await runtime.start()
    publisher = MqttService(MqttSettings(host="127.0.0.1", port=broker, client_id="test-pub"))
    pub_task = asyncio.create_task(publisher.run())
    try:
        assert runtime.mqtt is not None
        assert await runtime.mqtt.wait_connected(5)
        assert await publisher.wait_connected(5)

        with runtime.hub.subscribe() as sub:
            payload = message(temperature_c=61.0)
            await publisher.publish(topic(), payload, qos=1)
            await publisher.publish(topic(), payload, qos=1)  # duplicate delivery
            event = json.loads(await asyncio.wait_for(sub.queue.get(), 5))

        assert event["type"] == "readings"
        assert event["items"][0]["metrics"]["temperature_c"] == 61.0

        async def stored() -> bool:
            async with get_sessionmaker()() as s:
                return (await s.scalar(select(func.count()).select_from(MachineReading))) == 1

        await _eventually(stored)
        await asyncio.sleep(0.2)
        assert runtime.ingest.stats.duplicates == 1

        resp = await db_client.get("/api/v1/health")
        mqtt = next(d for d in resp.json()["dependencies"] if d["name"] == "mqtt")
        assert mqtt["status"] == "ok"
    finally:
        pub_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pub_task
        await runtime.stop()


async def test_simulator_command_round_trip_over_mqtt(client: AsyncClient, broker: int) -> None:
    settings = get_settings().model_copy(update={"mqtt_enabled": True, "mqtt_port": broker})
    runtime = TelemetryRuntime(settings)
    app.state.telemetry = runtime
    commands: TypeAdapter[SimulatorCommand] = TypeAdapter(SimulatorCommand)
    status_topic = f"industrialtwin/{FACTORY}/simulator/status"

    def sim_status(running: bool, last: CommandResult | None = None) -> bytes:
        return SimulatorStatus(
            online=True,
            factory_id=FACTORY,
            running=running,
            updated_at=datetime.now(UTC),
            last_command=last,
        ).to_json()

    # A minimal stand-in for the simulator process.
    async def on_command(_topic: str, payload: bytes) -> None:
        cmd = commands.validate_json(payload)
        ack = CommandResult(command_id=cmd.command_id, ok=True)
        await fake_sim.publish(status_topic, sim_status(cmd.action == "start", ack), retain=True)

    fake_sim = MqttService(
        MqttSettings(host="127.0.0.1", port=broker, client_id="fake-sim"),
        subscriptions=[(f"industrialtwin/{FACTORY}/simulator/command", 1)],
        on_message=on_command,
    )
    sim_task = asyncio.create_task(fake_sim.run())
    await runtime.start()
    try:
        assert await fake_sim.wait_connected(5)
        await fake_sim.publish(status_topic, sim_status(False), retain=True)
        assert runtime.mqtt is not None and await runtime.mqtt.wait_connected(5)

        async def sim_known() -> bool:
            return runtime.simulator.status is not None

        await _eventually(sim_known)
        resp = await client.post("/api/v1/simulator/start")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"]["running"] is True
    finally:
        sim_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sim_task
        await runtime.stop()
