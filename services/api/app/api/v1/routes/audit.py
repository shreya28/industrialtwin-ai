"""Audit log (milestone 7): who changed what, newest first. Read-only."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import PaginationDep, SessionDep, paginate
from app.models.operations import AuditLog
from app.operations.views import users
from app.schemas.common import Page
from app.schemas.operations import AuditRead

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=Page[AuditRead])
async def list_audit(
    session: SessionDep,
    page: PaginationDep,
    entity_type: Annotated[str | None, Query(max_length=32)] = None,
    entity_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    action: Annotated[str | None, Query(max_length=64)] = None,
) -> Page[AuditRead]:
    stmt = select(AuditLog)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if actor_id:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    stmt = stmt.order_by(AuditLog.at.desc(), AuditLog.id)
    items, total = await paginate(session, stmt, page)
    refs = await users(session, [a.actor_id for a in items])
    return Page(
        items=[
            AuditRead(
                id=a.id,
                at=a.at,
                actor=refs.get(a.actor_id) if a.actor_id else None,
                action=a.action,
                entity_type=a.entity_type,
                entity_id=a.entity_id,
                changes=a.changes or {},
            )
            for a in items
        ],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )
