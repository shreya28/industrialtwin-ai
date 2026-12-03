"""Milestone 11 connectors end to end against simulated external systems: the manager with
the simulated connector, an external MQTT broker (amqtt, in-process), an OPC UA server
(asyncua, in-process) and a weather API (mock HTTP transport). No real plant, broker or
provider is contacted."""

import asyncio
import contextlib
import json
import socket
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from asyncua.server.server import Server
from httpx import AsyncClient
from industrialtwin_common.mqtt import MqttService, MqttSettings
from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.integrations.manager import IntegrationManager
from app.integrations.weather import WeatherSource
from app.models import EnvironmentReading, Integration, IntegrationEvent, MachineReading
from app.telemetry.runtime import TelemetryRuntime
from tests.conftest import create, make_asset, make_site
from tests.test_mqtt_integration import broker  # noqa: F401 - in-process MQTT broker fixture

API = "/api/v1"
pytestmark = pytest.mark.simulated_external


async def eventually(check: Callable[[], Awaitable[bool]], limit_s: float = 8.0) -> None:
    async with asyncio.timeout(limit_s):
        while not await check():  # noqa: ASYNC110
            await asyncio.sleep(0.05)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture
async def manager(fresh_runtime: TelemetryRuntime) -> AsyncIterator[IntegrationManager]:
    assert fresh_runtime.integrations is not None
    yield fresh_runtime.integrations
    await fresh_runtime.integrations.stop_all()


async def setup(c: AsyncClient) -> tuple[str, str]:
    site = await make_site(c)
    asset = await make_asset(c, site["id"], tag="PMP-1")
    return site["id"], asset["id"]


async def stored_readings() -> list[MachineReading]:
    async with get_sessionmaker()() as s:
        return list(await s.scalars(select(MachineReading).order_by(MachineReading.time)))


async def integration_row(integration_id: str) -> Integration:
    async with get_sessionmaker()() as s:
        row = await s.get(Integration, uuid.UUID(integration_id))
        assert row is not None
        return row


# --- simulated connector through the manager ----------------------------------------------


async def test_manager_runs_the_simulated_connector_and_records_status(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime, manager: IntegrationManager
) -> None:
    c = db_client
    site_id, _ = await setup(c)
    sim = await create(
        c,
        f"{API}/integrations",
        kind="simulated",
        name="Bench",
        site_id=site_id,
        config={"interval_s": 0.5, "seed": 7},
        enabled=True,
    )
    probe = (await c.post(f"{API}/integrations/{sim['id']}/test")).json()
    assert probe["ok"] is True and probe["simulated"] is True
    assert probe["detail"]["machines"] == ["PMP-1"]

    await fresh_runtime.registry.refresh()
    await manager.sync()
    await eventually(lambda: _queued(fresh_runtime, 2))
    await fresh_runtime.ingest.drain()
    readings = await stored_readings()
    assert len(readings) >= 2
    # Simulated readings carry simulation truth, so they are never mistaken for real data.
    assert all(r.sim_health is not None for r in readings)

    await manager.sync()  # persist status and counters
    row = await integration_row(sim["id"])
    assert row.status.value == "connected" and row.last_success_at is not None
    assert row.counters["ingest"]["stored"] >= 2
    got = (await c.get(f"{API}/integrations/{sim['id']}")).json()
    assert got["running"] is True and got["simulated"] is True
    events = (await c.get(f"{API}/integrations/{sim['id']}/events")).json()
    assert {"started", "connected", "test"} <= {e["kind"] for e in events}

    resp = await c.patch(f"{API}/integrations/{sim['id']}", json={"enabled": False})
    assert resp.json()["status"] == "disabled"
    await manager.sync()
    assert manager.running == {}
    assert (await integration_row(sim["id"])).status.value == "disabled"


async def _queued(runtime: TelemetryRuntime, n: int) -> bool:
    return runtime.ingest.queue.qsize() >= n


async def test_invalid_stored_configuration_is_reported_not_run(
    db_client: AsyncClient, manager: IntegrationManager
) -> None:
    site_id, _ = await setup(db_client)
    sim = await create(
        db_client,
        f"{API}/integrations",
        kind="simulated",
        name="Bench",
        site_id=site_id,
        config={},
        enabled=True,
    )
    async with get_sessionmaker()() as s:  # e.g. edited directly in the database
        row = await s.get(Integration, sim["id"])
        assert row is not None
        row.config = {"interval_s": "often"}
        await s.commit()
    await manager.sync()
    assert manager.running == {}
    row = await integration_row(sim["id"])
    assert row.status.value == "error" and "Invalid configuration" in (row.last_error or "")


# --- external MQTT broker -----------------------------------------------------------------


async def test_external_mqtt_connector_maps_validates_and_deduplicates(
    db_client: AsyncClient,
    fresh_runtime: TelemetryRuntime,
    manager: IntegrationManager,
    broker: int,  # noqa: F811
) -> None:
    c = db_client
    site_id, _ = await setup(c)
    config = {
        "host": "127.0.0.1",
        "port": broker,
        "tls": False,
        "topics": ["plant/+/telemetry"],
        "machine_topic_level": 1,
        "machine_map": {"pump-1": "PMP-1"},
        "timestamp_field": "ts",
        "metrics": {"temperature_c": "d.t", "vibration_mm_s": "d.v"},
    }
    mqtt = await create(
        c,
        f"{API}/integrations",
        kind="mqtt",
        name="Gateway",
        site_id=site_id,
        config=config,
        enabled=True,
    )
    probe = (await c.post(f"{API}/integrations/{mqtt['id']}/test")).json()
    assert probe == {
        "ok": True,
        "message": f"Connected to 127.0.0.1:{broker}",
        "detail": {"tls": False},
        "simulated": False,
    }

    await fresh_runtime.registry.refresh()
    await manager.sync()
    connector = manager.running[uuid.UUID(mqtt["id"])].connector
    await eventually(lambda: _connected(connector))

    ts = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
    good = {"ts": ts, "d": {"t": 61.2, "v": 2.2}}
    publisher = MqttService(MqttSettings(host="127.0.0.1", port=broker, client_id="plant-gw"))
    pub = asyncio.create_task(publisher.run())
    try:
        assert await publisher.wait_connected(5)
        for topic, body in (
            ("plant/pump-1/telemetry", json.dumps(good)),
            ("plant/pump-1/telemetry", json.dumps(good)),  # redelivered duplicate
            ("plant/pump-1/telemetry", "{broken"),
            ("plant/pump-1/telemetry", json.dumps({"ts": ts, "d": {"t": 9_999}})),
            ("plant/PMP-7/telemetry", json.dumps(good)),  # not registered
        ):
            await publisher.publish(topic, body.encode())
        await eventually(lambda: _count(connector, "messages", 5))
    finally:
        pub.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pub
    await fresh_runtime.ingest.drain()

    readings = await stored_readings()
    assert len(readings) == 1 and readings[0].temperature_c == 61.2
    assert readings[0].sim_health is None  # real (not simulated) data
    stats = fresh_runtime.ingest.sources[connector.source]
    assert (stats.stored, stats.duplicates) == (1, 1)
    assert (stats.rejected_invalid, stats.rejected_unknown_machine) == (2, 1)
    await manager.sync()
    row = await integration_row(mqtt["id"])
    assert row.status.value == "degraded"  # working, but rejecting some data
    async with get_sessionmaker()() as s:
        kinds = set(
            await s.scalars(
                select(IntegrationEvent.kind).where(IntegrationEvent.integration_id == row.id)
            )
        )
    assert {"connected", "invalid", "unknown_machine"} <= kinds


async def test_mqtt_connector_reports_an_unreachable_broker(
    db_client: AsyncClient, manager: IntegrationManager
) -> None:
    site_id, _ = await setup(db_client)
    port = free_port()  # nothing listens here
    mqtt = await create(
        db_client,
        f"{API}/integrations",
        kind="mqtt",
        name="Down",
        site_id=site_id,
        config={
            "host": "127.0.0.1",
            "port": port,
            "tls": False,
            "topics": ["x/#"],
            "machine_topic_level": 1,
            "metrics": {"temperature_c": "t"},
        },
        enabled=True,
    )
    probe = (await db_client.post(f"{API}/integrations/{mqtt['id']}/test")).json()
    assert probe["ok"] is False and probe["message"].startswith("Could not connect")
    await manager.sync()
    connector = manager.running[uuid.UUID(mqtt["id"])].connector
    await eventually(lambda: _has_error(connector))
    await manager.sync()
    row = await integration_row(mqtt["id"])
    assert row.status.value == "error" and str(port) in (row.last_error or "")
    # Retry restarts the connector straight away (still failing here).
    resp = await db_client.post(f"{API}/integrations/{mqtt['id']}/retry")
    assert resp.status_code == 200 and resp.json()["running"] is True


async def _connected(connector: Any) -> bool:
    return bool(connector.connected)


async def _count(connector: Any, name: str, n: int) -> bool:
    return int(connector.counters.get(name, 0)) >= n


async def _has_error(connector: Any) -> bool:
    return connector.last_error is not None


# --- OPC UA -------------------------------------------------------------------------------


@pytest.fixture
async def opcua_server() -> AsyncIterator[tuple[str, dict[str, str], Any]]:
    port = free_port()
    endpoint = f"opc.tcp://127.0.0.1:{port}/itw/"
    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    idx = await server.register_namespace("urn:industrialtwin:test")
    pump = await server.nodes.objects.add_object(idx, "Pump1")
    temp = await pump.add_variable(idx, "Temperature", 58.5)
    vib = await pump.add_variable(idx, "Vibration", 2.1)
    nodes = {"temperature_c": temp.nodeid.to_string(), "vibration_mm_s": vib.nodeid.to_string()}
    async with server:
        yield endpoint, nodes, temp


async def test_opcua_connector_polls_nodes_into_readings(
    db_client: AsyncClient,
    fresh_runtime: TelemetryRuntime,
    manager: IntegrationManager,
    opcua_server: tuple[str, dict[str, str], Any],
) -> None:
    endpoint, nodes, temp = opcua_server
    c = db_client
    site_id, _ = await setup(c)
    config = {
        "endpoint": endpoint,
        "sampling_interval_s": 0.5,
        "machines": [{"tag": "PMP-1", "nodes": nodes}],
    }
    opc = await create(
        c,
        f"{API}/integrations",
        kind="opcua",
        name="PLC",
        site_id=site_id,
        config=config,
        enabled=True,
    )
    probe = (await c.post(f"{API}/integrations/{opc['id']}/test")).json()
    assert probe["ok"] is True and probe["detail"]["values"]["PMP-1"]["temperature_c"] == 58.5

    await fresh_runtime.registry.refresh()
    await manager.sync()
    connector = manager.running[uuid.UUID(opc["id"])].connector
    await eventually(lambda: _count_stats(fresh_runtime, connector.source, "queued", 1))
    await temp.write_value(63.0)  # a new value has a new source timestamp: a new reading
    await eventually(lambda: _count_stats(fresh_runtime, connector.source, "queued", 3))
    await fresh_runtime.ingest.drain()
    readings = await stored_readings()
    temps = {r.temperature_c for r in readings}
    assert {58.5, 63.0} <= temps
    # Unchanged values keep their source timestamp, so repeated polls are duplicates.
    stats = fresh_runtime.ingest.sources[connector.source]
    assert stats.stored == len(readings) and stats.duplicates >= 1
    await manager.sync()
    assert (await integration_row(opc["id"])).status.value == "connected"

    bad = {**config, "machines": [{"tag": "PMP-1", "nodes": {"temperature_c": "ns=2;i=999999"}}]}
    await c.patch(f"{API}/integrations/{opc['id']}", json={"config": bad})
    probe = (await c.post(f"{API}/integrations/{opc['id']}/test")).json()
    assert probe["ok"] is False and "node(s) failed" in probe["message"]


async def test_opcua_connector_reports_an_unreachable_server(
    db_client: AsyncClient, manager: IntegrationManager
) -> None:
    site_id, _ = await setup(db_client)
    config = {
        "endpoint": f"opc.tcp://127.0.0.1:{free_port()}/none/",
        "timeout_s": 1,
        "machines": [{"tag": "PMP-1", "nodes": {"temperature_c": "ns=2;i=2"}}],
    }
    opc = await create(
        db_client, f"{API}/integrations", kind="opcua", name="Down", site_id=site_id, config=config
    )
    probe = (await db_client.post(f"{API}/integrations/{opc['id']}/test")).json()
    assert probe["ok"] is False and probe["message"].startswith("Could not read")


async def _count_stats(runtime: TelemetryRuntime, source: str, field: str, n: int) -> bool:
    stats = runtime.ingest.sources.get(source)
    return stats is not None and int(getattr(stats, field)) >= n


# --- weather ------------------------------------------------------------------------------

OBSERVATION = {
    "current": {
        "time": 1_764_590_400,
        "temperature_2m": 29.1,
        "relative_humidity_2m": 74,
        "surface_pressure": 1006.4,
        "wind_speed_10m": 4.2,
        "precipitation": 0.3,
    }
}


async def test_weather_source_stores_provider_observations_once(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime, manager: IntegrationManager
) -> None:
    calls: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=OBSERVATION)

    manager.http_transport = httpx.MockTransport(provider)
    c = db_client
    site_id, _ = await setup(c)
    weather = await create(
        c,
        f"{API}/integrations",
        kind="weather",
        name="Chennai weather",
        site_id=site_id,
        config={"provider": "open_meteo", "latitude": 13.08, "longitude": 80.27},
        enabled=True,
    )
    await manager.sync()
    await eventually(lambda: _env_rows(1))
    connector = manager.running[uuid.UUID(weather["id"])].connector
    assert isinstance(connector, WeatherSource)
    async with connector._client() as client:
        assert await connector.sync_once(client) is False  # same observation: not stored twice
    assert calls[0].url.params["latitude"] == "13.08"
    assert calls[0].url.params["wind_speed_unit"] == "ms"
    await manager.sync()
    assert (await integration_row(weather["id"])).status.value == "connected"

    key = await create(
        c,
        f"{API}/integrations/api-keys",
        name="BI",
        scopes=["environment:read"],
        all_sites=True,
    )
    headers = {"x-api-key": key["key"]}
    items = (await c.get(f"{API}/public/environment", headers=headers)).json()["items"]
    assert items[0]["temperature_c"] == 29.1 and items[0]["provider"] == "open_meteo"
    exported = (await c.get(f"{API}/integrations/export/environment")).text
    assert "open_meteo" in exported and "29.1" in exported


async def test_weather_failures_store_nothing_and_mark_the_integration(
    db_client: AsyncClient, manager: IntegrationManager
) -> None:
    manager.http_transport = httpx.MockTransport(lambda r: httpx.Response(502))
    site_id, _ = await setup(db_client)
    weather = await create(
        db_client,
        f"{API}/integrations",
        kind="weather",
        name="W",
        site_id=site_id,
        config={"provider": "open_meteo", "latitude": 1, "longitude": 2},
        enabled=True,
    )
    probe = (await db_client.post(f"{API}/integrations/{weather['id']}/test")).json()
    assert probe == {
        "ok": False,
        "message": "provider answered HTTP 502",
        "detail": {},
        "simulated": False,
    }
    await manager.sync()
    connector = manager.running[uuid.UUID(weather["id"])].connector
    await eventually(lambda: _has_error(connector))
    await manager.sync()
    row = await integration_row(weather["id"])
    assert row.status.value == "error" and "HTTP 502" in (row.last_error or "")
    assert not await _env_rows(1)


async def _env_rows(n: int) -> bool:
    async with get_sessionmaker()() as s:
        count = await s.scalar(select(func.count()).select_from(EnvironmentReading))
    return (count or 0) >= n
