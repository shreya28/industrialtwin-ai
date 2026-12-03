"""Notifications: who is told about what, and through which channels.

Architecture (extensible):

* ``NotificationService.notify`` decides the recipients and writes one ``Notification``
  row per recipient (the in-app inbox is the system of record).
* Each configured ``Channel`` then delivers the same notifications. ``in_app`` publishes a
  live event so open browsers and apps refresh their unread count. ``push`` (milestone 13,
  ``app/operations/push.py``) sends a privacy-safe mobile push through Expo.
* Channels are enabled with ``NOTIFICATION_CHANNELS``. An unknown name fails at startup
  instead of silently dropping messages. Email is not implemented.
"""

import uuid
from collections.abc import Callable, Iterable, Sequence
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Asset, Site, SiteMembership
from app.models.operations import AlertSeverity, Notification, User, UserRole
from app.telemetry.hub import Hub

# Who hears about critical alerts and new incidents when nobody is assigned yet.
# Only people who can reach the machine's site are told (milestone 8).
RESPONDER_ROLES = (UserRole.OPERATOR, UserRole.MAINTENANCE_ENGINEER, UserRole.SITE_MANAGER)


class Channel(Protocol):
    name: str

    async def deliver(self, notifications: Sequence[Notification]) -> None: ...


class InAppChannel:
    """Rows are already stored; tell connected browsers which inboxes changed."""

    name = "in_app"

    def __init__(self, hub: Hub) -> None:
        self.hub = hub

    async def deliver(self, notifications: Sequence[Notification]) -> None:
        recipients = sorted({str(n.recipient_id) for n in notifications})
        if recipients:
            self.hub.publish({"type": "notifications", "recipients": recipients})


def _push_channel(hub: Hub) -> Channel:
    from app.operations.push import PushChannel  # imported lazily: needs httpx and the DB

    return PushChannel(hub)


CHANNELS: dict[str, Callable[[Hub], Channel]] = {"in_app": InAppChannel, "push": _push_channel}


def build_channels(names: Iterable[str], hub: Hub) -> list[Channel]:
    channels: list[Channel] = []
    for name in names:
        if name not in CHANNELS:
            raise ValueError(
                f"Unknown notification channel {name!r}; available: {', '.join(CHANNELS)}"
            )
        channels.append(CHANNELS[name](hub))
    return channels


class NotificationService:
    def __init__(self, channels: list[Channel]) -> None:
        self.channels = channels

    @staticmethod
    async def _site_people(
        session: AsyncSession, asset_id: uuid.UUID, roles: Iterable[UserRole]
    ) -> list[uuid.UUID]:
        """Active users with one of ``roles`` who are members of the asset's site."""
        rows = await session.scalars(
            select(User.id)
            .join(SiteMembership, SiteMembership.user_id == User.id)
            .join(Asset, Asset.site_id == SiteMembership.site_id)
            .join(Site, Site.id == Asset.site_id)
            .where(
                Asset.id == asset_id,
                User.organization_id == Site.organization_id,
                User.active.is_(True),
                User.password_hash.is_not(None),
                User.role.in_(list(roles)),
            )
        )
        return list(rows)

    async def responders(self, session: AsyncSession, asset_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._site_people(session, asset_id, RESPONDER_ROLES)

    async def technicians(self, session: AsyncSession, asset_id: uuid.UUID) -> list[uuid.UUID]:
        return await self._site_people(session, asset_id, [UserRole.MAINTENANCE_ENGINEER])

    def notify(
        self,
        session: AsyncSession,
        recipients: Iterable[uuid.UUID | None],
        *,
        kind: str,
        severity: AlertSeverity,
        title: str,
        body: str = "",
        link: str | None = None,
        entity_type: str | None = None,
        entity_id: uuid.UUID | None = None,
        exclude: uuid.UUID | None = None,
    ) -> list[Notification]:
        """Add one notification per distinct recipient (not the actor who caused it)."""
        out: list[Notification] = []
        for rid in dict.fromkeys(r for r in recipients if r is not None and r != exclude):
            n = Notification(
                id=uuid.uuid4(),
                recipient_id=rid,
                kind=kind,
                severity=severity,
                title=title[:200],
                body=body,
                link=link,
                entity_type=entity_type,
                entity_id=entity_id,
            )
            session.add(n)
            out.append(n)
        return out

    async def deliver(self, notifications: Sequence[Notification]) -> None:
        """Call after the transaction that stored them has committed."""
        if not notifications:
            return
        for channel in self.channels:
            await channel.deliver(notifications)
