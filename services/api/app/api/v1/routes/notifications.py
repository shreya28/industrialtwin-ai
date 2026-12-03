"""Notification centre for the signed-in user (milestone 7) and push devices (milestone 13).

Every route is scoped to the authenticated user: nobody can read, mark or register
notifications or devices for anyone else.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import delete, func, select, update

from app.api.actor import ActorDep, require_actor
from app.api.deps import PaginationDep, SessionDep, paginate
from app.core.config import get_settings
from app.models.operations import Notification
from app.models.push import PushDevice
from app.operations.push import mask_token, valid_expo_token
from app.schemas.common import Page
from app.schemas.operations import NotificationRead, UnreadCount
from app.schemas.push import PushDeviceIn, PushDeviceOut, PushDeviceToken, PushRegistration

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=Page[NotificationRead])
async def list_notifications(
    session: SessionDep, page: PaginationDep, actor: ActorDep, unread_only: bool = False
) -> Page[NotificationRead]:
    user = require_actor(actor)
    stmt = select(Notification).where(Notification.recipient_id == user.id)
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    stmt = stmt.order_by(Notification.created_at.desc(), Notification.id)
    items, total = await paginate(session, stmt, page)
    return Page(
        items=[NotificationRead.model_validate(n) for n in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/unread-count", response_model=UnreadCount)
async def unread_count(session: SessionDep, actor: ActorDep) -> UnreadCount:
    channels = get_settings().notification_channel_list
    if actor is None:
        return UnreadCount(unread=0, channels=channels)
    n = await session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(Notification.recipient_id == actor.id, Notification.read_at.is_(None))
    )
    return UnreadCount(unread=n or 0, channels=channels)


@router.post("/read-all", response_model=UnreadCount)
async def read_all(session: SessionDep, actor: ActorDep) -> UnreadCount:
    user = require_actor(actor)
    await session.execute(
        update(Notification)
        .where(Notification.recipient_id == user.id, Notification.read_at.is_(None))
        .values(read_at=datetime.now(UTC))
    )
    await session.commit()
    return UnreadCount(unread=0, channels=get_settings().notification_channel_list)


@router.post("/{notification_id}/read", response_model=NotificationRead)
async def mark_read(
    notification_id: uuid.UUID, session: SessionDep, actor: ActorDep
) -> Notification:
    user = require_actor(actor)
    note = await session.get(Notification, notification_id)
    if note is None or note.recipient_id != user.id:
        # Other people's notifications are indistinguishable from missing ones.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    if note.read_at is None:
        note.read_at = datetime.now(UTC)
        await session.commit()
    return note


# --- push devices (milestone 13) -----------------------------------------------------------


def _device_out(d: PushDevice) -> PushDeviceOut:
    return PushDeviceOut(
        id=d.id,
        platform=d.platform,
        app_version=d.app_version,
        token_hint=mask_token(d.token),
        created_at=d.created_at,
        last_seen_at=d.last_seen_at,
        active=d.disabled_at is None,
    )


def _push_enabled() -> bool:
    return "push" in get_settings().notification_channel_list


@router.get("/devices", response_model=list[PushDeviceOut])
async def list_devices(session: SessionDep, actor: ActorDep) -> list[PushDeviceOut]:
    """The signed-in user's devices registered for push."""
    user = require_actor(actor)
    rows = await session.scalars(
        select(PushDevice)
        .where(PushDevice.user_id == user.id)
        .order_by(PushDevice.last_seen_at.desc())
    )
    return [_device_out(d) for d in rows]


@router.post("/devices", response_model=PushRegistration)
async def register_device(
    body: PushDeviceIn, session: SessionDep, actor: ActorDep
) -> PushRegistration:
    """Register (or refresh) this device's push token for the signed-in user.

    A token already registered to someone else moves to the caller: the person signed in on
    a device is the one who should receive its notifications.
    """
    user = require_actor(actor)
    if not valid_expo_token(body.token):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Not an Expo push token")
    now = datetime.now(UTC)
    device = await session.scalar(select(PushDevice).where(PushDevice.token == body.token))
    if device is None:
        device = PushDevice(
            id=uuid.uuid4(),
            user_id=user.id,
            provider="expo",
            token=body.token,
            platform=body.platform,
            app_version=body.app_version,
            created_at=now,
            last_seen_at=now,
        )
        session.add(device)
    else:
        device.user_id = user.id
        device.platform = body.platform
        device.app_version = body.app_version
        device.last_seen_at = now
        device.disabled_at = None
        device.last_error = None
    await session.commit()
    await session.refresh(device)
    return PushRegistration(device=_device_out(device), push_enabled=_push_enabled())


@router.post("/devices/unregister", status_code=status.HTTP_204_NO_CONTENT)
async def unregister_device(body: PushDeviceToken, session: SessionDep, actor: ActorDep) -> None:
    """Stop pushing to this device (called on sign-out). Only the caller's own token is removed;
    any other token is ignored without saying whether it exists."""
    user = require_actor(actor)
    await session.execute(
        delete(PushDevice).where(PushDevice.token == body.token, PushDevice.user_id == user.id)
    )
    await session.commit()
