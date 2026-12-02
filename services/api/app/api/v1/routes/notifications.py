"""In-app notification centre for the acting user (milestone 7).

Only the in-app channel exists. The recipient is the ``X-Acting-User`` header, which is
asserted, not authenticated, until authentication lands.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select, update

from app.api.actor import ActorDep, require_actor
from app.api.deps import PaginationDep, SessionDep, get_or_404, paginate
from app.core.config import get_settings
from app.models.operations import Notification
from app.schemas.common import Page
from app.schemas.operations import NotificationRead, UnreadCount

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
    note = await get_or_404(session, Notification, notification_id)
    if note.recipient_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not your notification")
    if note.read_at is None:
        note.read_at = datetime.now(UTC)
        await session.commit()
    return note
