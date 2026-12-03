"""Telemetry ingestion pipeline.

    MQTT message ─┐
    connector ────┼─► validate (topic + schema + ids match) ─► resolve registered machine
        ─► evaluate state ─► bounded queue ─► batch writer:
            INSERT ... ON CONFLICT DO NOTHING RETURNING   (duplicates are skipped)
            UPSERT machine_states                          (only for newly stored rows)
            broadcast to WebSocket hub                      (after commit)

A separate watchdog marks machines OFFLINE when they stop reporting. The MQTT receive loop
only validates and enqueues, so slow database writes never stall message intake.

Milestone 11: external connectors (another MQTT broker, OPC UA, the simulated connector) and
the public API hand already-mapped ``TelemetryMessage`` objects to ``submit``. They name a
``source`` for per-source counters and are held to their own organization and site: a
machine outside that scope is treated as unknown.
"""

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from industrialtwin_common.messages import METRIC_FIELDS, TelemetryMessage
from industrialtwin_common.topics import TopicError, parse_telemetry_topic
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.workers import beat
from app.db.session import get_sessionmaker
from app.models import MachineReading, MachineState, MachineStateRecord
from app.telemetry.hub import Hub
from app.telemetry.registry import MachineInfo, MachineRegistry
from app.telemetry.state import evaluate

logger = logging.getLogger(__name__)

MAX_WRITE_ATTEMPTS = 3
BUILTIN_SOURCE = "mqtt"

SubmitOutcome = Literal["queued", "invalid", "unknown", "queue_full"]


@dataclass
class SourceStats:
    """Counters for one source of readings (the built-in MQTT path or one integration)."""

    received: int = 0
    queued: int = 0
    stored: int = 0
    duplicates: int = 0
    rejected_invalid: int = 0
    rejected_unknown_machine: int = 0
    dropped: int = 0
    last_received_at: datetime | None = None
    last_stored_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in vars(self).items()}


@dataclass
class IngestStats:
    received: int = 0
    stored: int = 0
    duplicates: int = 0
    rejected_invalid: int = 0
    rejected_unknown_machine: int = 0
    dropped_queue_full: int = 0
    dropped_write_failed: int = 0
    batches: int = 0
    last_message_at: datetime | None = None
    last_stored_at: datetime | None = None


@dataclass
class CurrentState:
    state: MachineState
    reasons: tuple[str, ...]
    since: datetime
    last_reading_at: datetime | None
    last_seen_monotonic: float = field(default=float("-inf"))


@dataclass(frozen=True)
class PendingReading:
    machine: MachineInfo
    message: TelemetryMessage
    state: MachineState
    reasons: tuple[str, ...]
    received_at: datetime
    source: str = BUILTIN_SOURCE


def _metrics(message: TelemetryMessage) -> dict[str, float | None]:
    return {name: getattr(message.metrics, name) for name in METRIC_FIELDS}


class IngestService:
    def __init__(
        self,
        registry: MachineRegistry,
        hub: Hub,
        *,
        batch_size: int = 500,
        flush_interval_s: float = 0.5,
        queue_size: int = 10_000,
        stale_after_s: float = 10.0,
    ) -> None:
        self.registry = registry
        self.hub = hub
        self.batch_size = batch_size
        self.flush_interval_s = flush_interval_s
        self.stale_after_s = stale_after_s
        self.queue: asyncio.Queue[PendingReading] = asyncio.Queue(maxsize=queue_size)
        self.stats = IngestStats()
        self.sources: dict[str, SourceStats] = {}
        self.current: dict[uuid.UUID, CurrentState] = {}
        self._last_reject_log = 0.0

    # --- startup ---------------------------------------------------------------------------

    async def load_states(self) -> None:
        """Seed in-memory states from the database. Staleness restarts from now."""
        async with get_sessionmaker()() as session:
            records = (await session.scalars(select(MachineStateRecord))).all()
        now = time.monotonic()
        for r in records:
            self.current[r.asset_id] = CurrentState(
                state=r.state,
                reasons=tuple(r.reasons),
                since=r.state_since,
                last_reading_at=r.last_reading_at,
                last_seen_monotonic=now,
            )

    # --- intake (runs inside the MQTT receive loop: must stay fast) ------------------------

    def source_stats(self, source: str) -> SourceStats:
        found = self.sources.get(source)
        if found is None:
            found = self.sources[source] = SourceStats()
        return found

    def _reject(self, kind: str, label: str, detail: object, source: str) -> None:
        src = self.source_stats(source)
        if kind == "unknown":
            self.stats.rejected_unknown_machine += 1
            src.rejected_unknown_machine += 1
        else:
            self.stats.rejected_invalid += 1
            src.rejected_invalid += 1
        now = time.monotonic()
        if now - self._last_reject_log > 5:  # rate-limit log noise from a bad publisher
            logger.warning("Rejected telemetry on %s (%s): %s", label, kind, detail)
            self._last_reject_log = now

    def _count_received(self, source: str) -> datetime:
        received_at = datetime.now(UTC)
        self.stats.received += 1
        self.stats.last_message_at = received_at
        src = self.source_stats(source)
        src.received += 1
        src.last_received_at = received_at
        return received_at

    async def handle_message(self, topic: str, payload: bytes) -> None:
        received_at = self._count_received(BUILTIN_SOURCE)
        try:
            addr = parse_telemetry_topic(topic)
            message = TelemetryMessage.model_validate_json(payload)
        except (TopicError, ValidationError) as exc:
            detail = exc.errors()[:3] if isinstance(exc, ValidationError) else exc
            self._reject("invalid", topic, detail, BUILTIN_SOURCE)
            return
        if (message.factory_id, message.machine_id) != (addr.factory_id, addr.machine_id):
            self._reject("invalid", topic, "topic and payload identities differ", BUILTIN_SOURCE)
            return
        await self._enqueue(message, BUILTIN_SOURCE, received_at, label=topic)

    def reject_invalid(self, source: str, label: str, detail: object) -> None:
        """Count a message a connector could not map (malformed payload, bad value)."""
        self._count_received(source)
        self._reject("invalid", label, detail, source)

    async def submit(
        self,
        message: TelemetryMessage,
        *,
        source: str,
        organization_id: uuid.UUID | None = None,
        site_id: uuid.UUID | None = None,
    ) -> SubmitOutcome:
        """Queue a validated reading from a connector or the public API.

        With ``organization_id``/``site_id`` the machine must belong to them; otherwise the
        reading is rejected as an unknown machine (a source never reaches another tenant).
        """
        received_at = self._count_received(source)
        label = f"{source}:{message.factory_id}/{message.machine_id}"
        return await self._enqueue(
            message,
            source,
            received_at,
            label=label,
            organization_id=organization_id,
            site_id=site_id,
        )

    async def _enqueue(
        self,
        message: TelemetryMessage,
        source: str,
        received_at: datetime,
        *,
        label: str,
        organization_id: uuid.UUID | None = None,
        site_id: uuid.UUID | None = None,
    ) -> SubmitOutcome:
        machine = await self.registry.resolve(message.factory_id, message.machine_id)
        if (
            machine is None
            or (organization_id is not None and machine.organization_id != organization_id)
            or (site_id is not None and machine.site_id != site_id)
        ):
            self._reject("unknown", label, "machine is not registered", source)
            return "unknown"

        result = evaluate(_metrics(message), machine.limits)
        pending = PendingReading(
            machine, message, result.state, result.reasons, received_at, source
        )
        try:
            self.queue.put_nowait(pending)
        except asyncio.QueueFull:
            self.stats.dropped_queue_full += 1
            self.source_stats(source).dropped += 1
            logger.error("Ingest queue full; dropping reading from %s", machine.machine_id)
            return "queue_full"
        self.source_stats(source).queued += 1
        return "queued"

    # --- batch writer ---------------------------------------------------------------------

    async def run_writer(self) -> None:
        while True:
            batch = [await self.queue.get()]
            deadline = time.monotonic() + self.flush_interval_s
            while len(batch) < self.batch_size:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    async with asyncio.timeout(remaining):
                        batch.append(await self.queue.get())
                except TimeoutError:
                    break
            await self._flush_with_retry(batch)

    async def drain(self) -> None:
        """Write everything currently queued (used on shutdown and in tests)."""
        batch: list[PendingReading] = []
        while not self.queue.empty():
            batch.append(self.queue.get_nowait())
        for i in range(0, len(batch), self.batch_size):
            await self._flush_with_retry(batch[i : i + self.batch_size])

    async def _flush_with_retry(self, batch: list[PendingReading]) -> None:
        for attempt in range(1, MAX_WRITE_ATTEMPTS + 1):
            try:
                await self.flush(batch)
                return
            except Exception:
                logger.exception(
                    "Writing %d readings failed (attempt %d/%d)",
                    len(batch),
                    attempt,
                    MAX_WRITE_ATTEMPTS,
                )
                await asyncio.sleep(0.5 * attempt)
        self.stats.dropped_write_failed += len(batch)
        for p in batch:
            self.source_stats(p.source).dropped += 1

    async def flush(self, batch: list[PendingReading]) -> None:
        if not batch:
            return
        # Redeliveries can land in the same batch. The database would keep one copy, but
        # every copy would then match the returned key, so de-duplicate here first.
        unique: dict[tuple[uuid.UUID, datetime], PendingReading] = {}
        for p in batch:
            unique.setdefault((p.machine.asset_id, p.message.timestamp), p)
        candidates = list(unique.values())
        rows = [
            {
                "asset_id": p.machine.asset_id,
                "time": p.message.timestamp,
                "id": p.message.message_id,
                "seq": p.message.seq,
                **_metrics(p.message),
                "state": p.state,
                "sim_scenario": p.message.sim.scenario if p.message.sim else None,
                "sim_health": p.message.sim.health if p.message.sim else None,
                "received_at": p.received_at,
            }
            for p in candidates
        ]
        stmt = (
            pg_insert(MachineReading)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["asset_id", "time"])
            .returning(MachineReading.asset_id, MachineReading.time)
        )
        async with get_sessionmaker()() as session:
            inserted = {(a, t) for a, t in await session.execute(stmt)}
            fresh = [p for p in candidates if (p.machine.asset_id, p.message.timestamp) in inserted]
            changed_states = self._apply_states(fresh)
            if changed_states:
                await session.execute(self._upsert_states(changed_states))
            await session.commit()

        self.stats.batches += 1
        self.stats.stored += len(fresh)
        self.stats.duplicates += len(batch) - len(fresh)
        now = datetime.now(UTC)
        stored_ids = {id(p) for p in fresh}
        for p in batch:
            src = self.source_stats(p.source)
            if id(p) in stored_ids:
                src.stored += 1
                src.last_stored_at = now
            else:
                src.duplicates += 1
        if fresh:
            self.stats.last_stored_at = now
            self._broadcast(fresh)

    def _apply_states(self, fresh: list[PendingReading]) -> dict[uuid.UUID, CurrentState]:
        """Update in-memory states from newly stored readings (latest per machine wins)."""
        now = time.monotonic()
        touched: dict[uuid.UUID, CurrentState] = {}
        for p in sorted(fresh, key=lambda p: p.message.timestamp):
            asset_id = p.machine.asset_id
            cur = self.current.get(asset_id)
            ts = p.message.timestamp
            if cur is not None and cur.last_reading_at and ts < cur.last_reading_at:
                continue  # late, out-of-order reading: stored, but does not move the state
            if cur is None or cur.state != p.state:
                if cur is not None:
                    logger.info(
                        "%s/%s: %s -> %s %s",
                        p.machine.factory_id,
                        p.machine.machine_id,
                        cur.state.value,
                        p.state.value,
                        p.reasons[:1],
                    )
                cur = CurrentState(p.state, p.reasons, ts, ts, now)
            else:
                cur.reasons, cur.last_reading_at, cur.last_seen_monotonic = p.reasons, ts, now
            self.current[asset_id] = cur
            touched[asset_id] = cur
        return touched

    @staticmethod
    def _upsert_states(states: dict[uuid.UUID, CurrentState]) -> Any:
        values = [
            {
                "asset_id": asset_id,
                "state": s.state,
                "reasons": list(s.reasons),
                "state_since": s.since,
                "last_reading_at": s.last_reading_at,
            }
            for asset_id, s in states.items()
        ]
        stmt = pg_insert(MachineStateRecord).values(values)
        return stmt.on_conflict_do_update(
            index_elements=["asset_id"],
            set_={
                "state": stmt.excluded.state,
                "reasons": stmt.excluded.reasons,
                "state_since": stmt.excluded.state_since,
                "last_reading_at": stmt.excluded.last_reading_at,
                "updated_at": datetime.now(UTC),
            },
        )

    def _broadcast(self, fresh: list[PendingReading]) -> None:
        self.hub.publish(
            {
                "type": "readings",
                "items": [
                    {
                        "id": str(p.machine.asset_id),
                        "machine_id": p.machine.machine_id,
                        "factory_id": p.machine.factory_id,
                        "time": p.message.timestamp.isoformat(),
                        "metrics": _metrics(p.message),
                        "sim_health": p.message.sim.health if p.message.sim else None,
                        "state": p.state.value,
                        "reasons": list(p.reasons),
                    }
                    for p in fresh
                ],
            }
        )

    # --- offline watchdog -----------------------------------------------------------------

    async def mark_stale(self) -> list[uuid.UUID]:
        """Mark machines OFFLINE that have not reported within ``stale_after_s``."""
        now_mono = time.monotonic()
        now = datetime.now(UTC)
        stale: dict[uuid.UUID, CurrentState] = {}
        for asset_id, cur in self.current.items():
            if cur.state is MachineState.OFFLINE:
                continue
            if now_mono - cur.last_seen_monotonic >= self.stale_after_s:
                reason = f"no telemetry for {self.stale_after_s:g}s"
                stale[asset_id] = CurrentState(
                    MachineState.OFFLINE,
                    (reason,),
                    now,
                    cur.last_reading_at,
                    cur.last_seen_monotonic,
                )
        if not stale:
            return []
        async with get_sessionmaker()() as session:
            await session.execute(self._upsert_states(stale))
            await session.commit()
        self.current.update(stale)
        for asset_id, s in stale.items():
            machine = self.registry.get(asset_id)
            logger.info("%s: -> offline", machine.machine_id if machine else asset_id)
            self.hub.publish(
                {
                    "type": "state",
                    "id": str(asset_id),
                    "machine_id": machine.machine_id if machine else None,
                    "state": s.state.value,
                    "reasons": list(s.reasons),
                    "since": s.since.isoformat(),
                }
            )
        return list(stale)

    async def run_watchdog(self, interval_s: float = 1.0) -> None:
        while True:
            await asyncio.sleep(interval_s)
            try:
                await self.mark_stale()
                beat("offline-watchdog")
            except Exception:
                logger.exception("Offline watchdog failed")
