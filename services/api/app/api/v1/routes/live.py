"""WebSocket stream of live events.

Events (JSON, one per frame):
    {"type": "hello", "simulator": {...} | null}
    {"type": "readings", "items": [{"id", "machine_id", "factory_id", "time", "metrics",
                                     "state", "reasons"}, ...]}
    {"type": "state", "id", "machine_id", "state", "reasons", "since"}   (e.g. -> offline)
    {"type": "simulator", "status": {...}}
    {"type": "heartbeat", "time"}

Clients should load a snapshot over REST first, then apply events. No auth yet (M6).
"""

import asyncio
import contextlib
import json
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.telemetry.runtime import TelemetryRuntime

router = APIRouter(tags=["live"])
logger = logging.getLogger(__name__)

HEARTBEAT_S = 15.0


@router.websocket("/ws/live")
async def live(websocket: WebSocket) -> None:
    runtime: TelemetryRuntime = websocket.app.state.telemetry
    await websocket.accept()
    sim = runtime.simulator.status
    await websocket.send_text(
        json.dumps({"type": "hello", "simulator": sim.model_dump(mode="json") if sim else None})
    )

    async def pump_events() -> None:
        with runtime.hub.subscribe() as sub:
            while True:
                try:
                    async with asyncio.timeout(HEARTBEAT_S):
                        message = await sub.queue.get()
                except TimeoutError:
                    message = json.dumps(
                        {"type": "heartbeat", "time": datetime.now(UTC).isoformat()}
                    )
                await websocket.send_text(message)

    async def watch_disconnect() -> None:
        # Clients don't send anything; this returns as soon as they disconnect.
        with contextlib.suppress(WebSocketDisconnect):
            while True:
                await websocket.receive_text()

    sender = asyncio.create_task(pump_events())
    receiver = asyncio.create_task(watch_disconnect())
    try:
        done, _ = await asyncio.wait({sender, receiver}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is sender and (exc := task.exception()) is not None:
                if not isinstance(exc, (WebSocketDisconnect, RuntimeError)):
                    logger.warning("WebSocket stream ended with error: %r", exc)
    finally:
        for task in (sender, receiver):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
