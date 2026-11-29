"""Ingestion pipeline against a real database: validation, storage, dedup, state, fan-out."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import func, select

from app.db.session import get_sessionmaker
from app.models import MachineReading, MachineState, MachineStateRecord
from app.telemetry.runtime import TelemetryRuntime
from tests.telemetry_helpers import message, raw, register_test_fleet, topic


def _with_metric(payload: bytes, **metrics: float) -> bytes:
    """Edit a valid message's JSON directly, bypassing schema validation."""
    data = json.loads(payload)
    data["metrics"].update(metrics)
    return json.dumps(data).encode()


async def _count() -> int:
    async with get_sessionmaker()() as s:
        return int(await s.scalar(select(func.count()).select_from(MachineReading)) or 0)


async def _states() -> dict[str, MachineStateRecord]:
    async with get_sessionmaker()() as s:
        rows = (await s.scalars(select(MachineStateRecord))).all()
    return {str(r.asset_id): r for r in rows}


async def test_valid_reading_is_stored_with_state_and_broadcast(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    ingest = fresh_runtime.ingest
    with fresh_runtime.hub.subscribe() as sub:
        await ingest.handle_message(topic(), message(temperature_c=56.5))
        await ingest.drain()
        event = json.loads(sub.queue.get_nowait())

    assert (ingest.stats.received, ingest.stats.stored) == (1, 1)
    assert event["type"] == "readings"
    [item] = event["items"]
    assert (item["machine_id"], item["state"]) == ("PMP-1", "normal")
    assert item["metrics"]["temperature_c"] == 56.5

    async with get_sessionmaker()() as s:
        row = await s.scalar(select(MachineReading))
    assert row is not None and row.temperature_c == 56.5 and row.state is MachineState.NORMAL
    assert row.time.tzinfo is not None


async def test_duplicate_delivery_is_stored_once(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    payload = message()
    ingest = fresh_runtime.ingest
    for _ in range(3):  # e.g. QoS 1 redelivery
        await ingest.handle_message(topic(), payload)
    await ingest.drain()
    await ingest.handle_message(topic(), payload)  # and again in a later batch
    await ingest.drain()
    assert await _count() == 1
    assert (ingest.stats.stored, ingest.stats.duplicates) == (1, 3)


async def test_rejects_bad_messages_without_storing(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    ingest = fresh_runtime.ingest
    bad: list[tuple[str, bytes]] = [
        (topic(), b"not json"),
        (topic(), raw(schema="industrialtwin.telemetry.v1", machine_id="PMP-1")),
        (topic(), _with_metric(message(), temperature_c=900)),  # physically implausible
        (topic("FAN-1"), message("PMP-1")),  # topic and payload disagree
        ("industrialtwin/TEST-PLANT/PMP-1/other", message()),
    ]
    for t, p in bad:
        await ingest.handle_message(t, p)
    await ingest.handle_message(topic("GHOST-9"), message("GHOST-9"))  # not registered
    await ingest.drain()

    assert ingest.stats.rejected_invalid == len(bad)
    assert ingest.stats.rejected_unknown_machine == 1
    assert await _count() == 0


async def test_state_follows_limits_and_is_persisted(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    ingest = fresh_runtime.ingest
    await ingest.handle_message(topic(), message(seconds_ago=2))
    await ingest.handle_message(topic(), message(seconds_ago=1, pressure_bar=1.5))
    await ingest.handle_message(topic("FAN-1"), message("FAN-1", rpm=None))
    await ingest.drain()

    states = {r.state for r in (await _states()).values()}
    assert states == {MachineState.CRITICAL, MachineState.WARNING}
    by_state = {r.state: r for r in (await _states()).values()}
    assert by_state[MachineState.CRITICAL].reasons[0].startswith("pressure_bar 1.5")
    assert by_state[MachineState.WARNING].reasons == ["rpm: no data from sensor"]


async def test_late_reading_is_stored_but_does_not_change_state(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    ingest = fresh_runtime.ingest
    now = datetime.now(UTC)
    await ingest.handle_message(topic(), message(at=now))
    await ingest.drain()
    await ingest.handle_message(topic(), message(at=now - timedelta(minutes=1), vibration_mm_s=9))
    await ingest.drain()
    assert await _count() == 2
    [state] = (await _states()).values()
    assert state.state is MachineState.NORMAL


async def test_watchdog_marks_silent_machines_offline_then_recovers(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    ingest = fresh_runtime.ingest
    ingest.stale_after_s = 0.05
    await ingest.handle_message(topic(), message(seconds_ago=1))
    await ingest.drain()

    events: list[dict[str, Any]] = []
    with fresh_runtime.hub.subscribe() as sub:
        await asyncio.sleep(0.1)
        assert len(await ingest.mark_stale()) == 1
        assert await ingest.mark_stale() == []  # already offline: no repeat
        while not sub.queue.empty():
            events.append(json.loads(sub.queue.get_nowait()))

    assert [(e["type"], e["state"]) for e in events] == [("state", "offline")]
    [record] = (await _states()).values()
    assert record.state is MachineState.OFFLINE

    await ingest.handle_message(topic(), message())  # reporting again
    await ingest.drain()
    [record] = (await _states()).values()
    assert record.state is MachineState.NORMAL


async def test_batches_many_readings(
    db_client: AsyncClient, fresh_runtime: TelemetryRuntime
) -> None:
    await register_test_fleet()
    ingest = fresh_runtime.ingest
    ingest.batch_size = 50
    start = datetime.now(UTC) - timedelta(minutes=10)
    for i in range(240):
        machine = "PMP-1" if i % 2 else "FAN-1"
        await ingest.handle_message(
            topic(machine), message(machine, at=start + timedelta(seconds=i))
        )
    await ingest.drain()
    assert await _count() == 240
    assert ingest.stats.batches == 5  # ceil(240 / 50)
