"""WebSocket stream of live events.

Events (JSON, one per frame):
    {"type": "hello", "simulator": {...} | null, "sites": [code, ...]}
    {"type": "readings", "items": [{"id", "machine_id", "factory_id", "time", "metrics",
                                     "state", "reasons"}, ...]}
    {"type": "state", "id", "machine_id", "state", "reasons", "since"}   (e.g. -> offline)
    {"type": "predictions" | "anomalies", "items": [...]}
    {"type": "alerts"}                     (something changed; refetch)
    {"type": "notifications"}              (your inbox changed; refetch)
    {"type": "simulator", "status": {...}} (platform organization only)
    {"type": "drift", "items": [...]}      (platform organization only)
    {"type": "heartbeat", "time"}

Milestone 8: the connection is authenticated like the REST API (session cookie or
``Authorization: Bearer``; browsers must connect from an allowed origin) and every event is
reduced to the caller's sites before it is sent. Event types without a rule are dropped, so a
new event type cannot leak by default. Access is re-checked on every heartbeat, so revoked
sessions, deactivated users and removed site memberships take effect within seconds.

Clients should load a snapshot over REST first, then apply events.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.api.access import SESSION_COOKIE, Access, access_from_token, origin_allowed
from app.db.session import get_sessionmaker
from app.telemetry.registry import MachineRegistry
from app.telemetry.runtime import TelemetryRuntime

router = APIRouter(tags=["live"])
logger = logging.getLogger(__name__)

HEARTBEAT_S = 15.0
POLICY_VIOLATION = status.WS_1008_POLICY_VIOLATION


def _token(websocket: WebSocket) -> tuple[str | None, bool]:
    header = websocket.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header[7:].strip() or None, False
    return websocket.cookies.get(SESSION_COOKIE), True


async def _authenticate(token: str) -> Access | None:
    async with get_sessionmaker()() as session:
        return await access_from_token(session, token)


class SiteView:
    """Reduces hub events to what one connection may see."""

    def __init__(self, access: Access, registry: MachineRegistry) -> None:
        self.registry = registry
        self.update(access)

    def update(self, access: Access) -> None:
        self.user_id = str(access.user.id)
        self.platform = access.is_platform_org
        self.codes = frozenset(s.code for s in access.sites.values() if not s.archived)

    def _visible_id(self, value: Any) -> bool:
        try:
            machine = self.registry.get(uuid.UUID(str(value)))
        except ValueError:
            return False
        return machine is not None and machine.factory_id in self.codes

    def _items(self, event: dict[str, Any], key: str) -> dict[str, Any] | None:
        items = [i for i in event.get("items", []) if self._visible_id(i.get(key))]
        return {**event, "items": items} if items else None

    def __call__(self, event: dict[str, Any]) -> dict[str, Any] | None:
        kind = event.get("type")
        if kind == "readings":
            items = [i for i in event.get("items", []) if i.get("factory_id") in self.codes]
            return {**event, "items": items} if items else None
        if kind == "state":
            return event if self._visible_id(event.get("id")) else None
        if kind in ("predictions", "anomalies"):
            return self._items(event, "machine_id")
        if kind == "alerts":
            return {"type": "alerts"}  # counts would reveal other sites' activity
        if kind == "notifications":
            mine = self.user_id in event.get("recipients", [])
            return {"type": "notifications"} if mine else None
        if kind in ("simulator", "drift"):
            return event if self.platform else None
        return None


@router.websocket("/ws/live")
async def live(websocket: WebSocket) -> None:
    runtime: TelemetryRuntime = websocket.app.state.telemetry
    token, from_cookie = _token(websocket)
    if from_cookie and not origin_allowed(websocket.headers.get("origin")):
        await websocket.close(POLICY_VIOLATION, "Cross-site connection refused")
        return
    access = await _authenticate(token) if token else None
    if access is None or token is None:
        await websocket.close(POLICY_VIOLATION, "Sign in required")
        return
    view = SiteView(access, runtime.registry)

    await websocket.accept()
    sim = runtime.simulator.status if view.platform else None
    await websocket.send_text(
        json.dumps(
            {
                "type": "hello",
                "simulator": sim.model_dump(mode="json") if sim else None,
                "sites": sorted(view.codes),
            }
        )
    )

    async def recheck() -> bool:
        current = await _authenticate(token)
        if current is None:
            await websocket.close(POLICY_VIOLATION, "Session ended")
            return False
        view.update(current)
        return True

    async def pump_events() -> None:
        loop = asyncio.get_running_loop()
        checked = loop.time()
        with runtime.hub.subscribe(view) as sub:
            while True:
                try:
                    async with asyncio.timeout(HEARTBEAT_S):
                        message = await sub.queue.get()
                except TimeoutError:
                    message = json.dumps(
                        {"type": "heartbeat", "time": datetime.now(UTC).isoformat()}
                    )
                if loop.time() - checked >= HEARTBEAT_S:
                    if not await recheck():
                        return
                    checked = loop.time()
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
