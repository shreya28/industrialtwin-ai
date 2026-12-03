"""Mobile push delivery (milestone 13).

``PushChannel`` is a notification channel (see ``app/operations/notify.py``): the in-app
notification rows stay the system of record, and push is only a nudge to open the app.

* **Provider:** the Expo push service (``PUSH_EXPO_URL``), which relays to APNs and FCM using
  the push credentials stored for the app in Expo. No device token or message is sent anywhere
  else. Requests time out after ``PUSH_TIMEOUT_S`` and are never retried.
* **What is pushed:** critical alerts, incidents (opened, assigned to you) and maintenance
  (assigned, due, overdue). Status chatter (``incident_status``, ``work_order_status``) stays
  in the in-app inbox.
* **Lock-screen privacy:** the visible text is generic ("Critical alert — open the app to view
  details"). Machine names, sites, readings and titles are never in the push payload; the data
  payload carries only the notification and record ids so a tap can open the right screen.
* **Token hygiene:** tokens are personal data: never logged, masked in API responses. A
  ``DeviceNotRegistered`` answer disables the device so it is not tried again.
* Sending happens in a background task after the transaction has committed, so a slow or
  unreachable push service never delays the request that raised the notification.
"""

import asyncio
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select, update

from app.core.config import get_settings
from app.db.session import get_sessionmaker
from app.models.operations import Notification
from app.models.push import PushDevice
from app.telemetry.hub import Hub

logger = logging.getLogger(__name__)

# kind -> (lock-screen title, Android channel). Kinds not listed are not pushed.
PUSH_KINDS: dict[str, tuple[str, str]] = {
    "critical_alert": ("Critical alert", "critical"),
    "incident_opened": ("New incident", "incidents"),
    "incident_assigned": ("Incident assigned to you", "incidents"),
    "work_order_assigned": ("Work order assigned to you", "maintenance"),
    "maintenance_due": ("Maintenance due soon", "maintenance"),
    "maintenance_overdue": ("Maintenance overdue", "maintenance"),
}
GENERIC_BODY = "Open IndustrialTwin AI to view the details."
EXPO_BATCH = 100  # Expo accepts up to 100 messages per request
EXPO_TOKEN_PREFIXES = ("ExponentPushToken[", "ExpoPushToken[")


def valid_expo_token(token: str) -> bool:
    return token.startswith(EXPO_TOKEN_PREFIXES) and token.endswith("]") and len(token) <= 255


def mask_token(token: str) -> str:
    """Enough to tell devices apart in a list; useless to anyone who reads it."""
    inner = token[token.find("[") + 1 : -1] if "[" in token else token
    return f"…{inner[-4:]}" if len(inner) > 4 else "…"


@dataclass(frozen=True)
class Outgoing:
    device_id: uuid.UUID
    message: dict[str, Any]


def build_message(notification: Notification, token: str) -> dict[str, Any] | None:
    spec = PUSH_KINDS.get(notification.kind)
    if spec is None:
        return None
    title, channel = spec
    critical = notification.kind == "critical_alert"
    return {
        "to": token,
        "title": title,
        "body": GENERIC_BODY,
        "sound": "default",
        "priority": "high" if critical else "default",
        "channelId": channel,
        # Only ids: enough to open the right screen after the user unlocks and signs in.
        "data": {
            "notification_id": str(notification.id),
            "kind": notification.kind,
            "entity_type": notification.entity_type,
            "entity_id": str(notification.entity_id) if notification.entity_id else None,
        },
    }


class PushChannel:
    name = "push"

    def __init__(self, hub: Hub, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.hub = hub
        self.transport = transport
        self._tasks: set[asyncio.Task[None]] = set()

    async def deliver(self, notifications: Sequence[Notification]) -> None:
        pushable = [n for n in notifications if n.kind in PUSH_KINDS]
        if not pushable:
            return
        task = asyncio.create_task(self._send_safely(pushable))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait for sends in flight (tests and shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _send_safely(self, notifications: Sequence[Notification]) -> None:
        try:
            await self.send(notifications)
        except Exception:
            logger.exception("Push delivery failed")

    async def send(self, notifications: Sequence[Notification]) -> int:
        """Send to every active device of each recipient. Returns messages accepted."""
        recipients = {n.recipient_id for n in notifications}
        async with get_sessionmaker()() as session:
            devices = (
                await session.scalars(
                    select(PushDevice).where(
                        PushDevice.user_id.in_(recipients),
                        PushDevice.disabled_at.is_(None),
                        PushDevice.provider == "expo",
                    )
                )
            ).all()
        by_user: dict[uuid.UUID, list[PushDevice]] = {}
        for d in devices:
            by_user.setdefault(d.user_id, []).append(d)
        outgoing: list[Outgoing] = []
        for n in notifications:
            for d in by_user.get(n.recipient_id, []):
                message = build_message(n, d.token)
                if message is not None:
                    outgoing.append(Outgoing(d.id, message))
        if not outgoing:
            return 0

        accepted = 0
        dead: dict[uuid.UUID, str] = {}
        settings = get_settings()
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if settings.expo_access_token is not None:
            headers["Authorization"] = f"Bearer {settings.expo_access_token.get_secret_value()}"
        async with httpx.AsyncClient(
            timeout=settings.push_timeout_s, transport=self.transport
        ) as client:
            for i in range(0, len(outgoing), EXPO_BATCH):
                batch = outgoing[i : i + EXPO_BATCH]
                try:
                    res = await client.post(
                        settings.push_expo_url, json=[o.message for o in batch], headers=headers
                    )
                except httpx.HTTPError as exc:
                    logger.warning("Push service unreachable: %s", type(exc).__name__)
                    continue
                if res.status_code != 200:
                    logger.warning("Push service answered %s", res.status_code)
                    continue
                try:
                    tickets = res.json().get("data", [])
                except ValueError:
                    logger.warning("Push service sent an unreadable answer")
                    continue
                for o, ticket in zip(batch, tickets, strict=False):
                    if ticket.get("status") == "ok":
                        accepted += 1
                        continue
                    error = str((ticket.get("details") or {}).get("error") or "error")[:64]
                    if error == "DeviceNotRegistered":
                        dead[o.device_id] = error
                    else:
                        logger.warning("Push message rejected: %s", error)
        if dead:
            async with get_sessionmaker()() as session:
                for device_id, error in dead.items():
                    await session.execute(
                        update(PushDevice)
                        .where(PushDevice.id == device_id)
                        .values(disabled_at=datetime.now(UTC), last_error=error)
                    )
                await session.commit()
            logger.info("Disabled %d push device(s) the provider no longer knows", len(dead))
        return accepted
