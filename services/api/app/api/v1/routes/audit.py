"""Audit log (milestone 7; scoped and searchable in milestone 8). Read-only: there is no
endpoint that changes or deletes entries, and the database refuses UPDATE and DELETE.

Organization admins see everything in their organization, including organization-level
entries (people, invitations, sign-ins). Site managers see the entries of their sites.
"""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import String, cast, or_, select

from app.api.access import AccessDep
from app.api.deps import PaginationDep, SessionDep, paginate
from app.auth.permissions import Permission
from app.models.operations import AuditLog, User
from app.operations.views import users
from app.schemas.common import Page
from app.schemas.operations import AuditRead

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=Page[AuditRead])
async def list_audit(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    site_id: uuid.UUID | None = None,
    entity_type: Annotated[str | None, Query(max_length=32)] = None,
    entity_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    action: Annotated[
        str | None, Query(max_length=64, description="Exact action, or a prefix ending in '.'")
    ] = None,
    q: Annotated[
        str | None, Query(max_length=100, description="Search action, actor and details")
    ] = None,
    start: Annotated[datetime | None, Query(description="Inclusive")] = None,
    end: Annotated[datetime | None, Query(description="Exclusive")] = None,
) -> Page[AuditRead]:
    access.require(Permission.AUDIT_READ)
    stmt = select(AuditLog).where(AuditLog.organization_id == access.organization.id)
    if site_id is not None:
        stmt = stmt.where(AuditLog.site_id.in_(access.site_scope(site_id)))
    elif access.is_org_admin:
        pass  # organization-level entries (site_id NULL) included
    else:
        stmt = stmt.where(AuditLog.site_id.in_(access.site_ids))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if actor_id:
        stmt = stmt.where(AuditLog.actor_id == actor_id)
    if action:
        stmt = stmt.where(
            AuditLog.action.startswith(action)
            if action.endswith(".")
            else AuditLog.action == action
        )
    if start:
        stmt = stmt.where(AuditLog.at >= start)
    if end:
        stmt = stmt.where(AuditLog.at < end)
    if q:
        pattern = f"%{q}%"
        actors = select(User.id).where(User.name.ilike(pattern) | User.email.ilike(pattern))
        stmt = stmt.where(
            or_(
                AuditLog.action.ilike(pattern),
                AuditLog.entity_type.ilike(pattern),
                cast(AuditLog.changes, String).ilike(pattern),
                AuditLog.actor_id.in_(actors),
            )
        )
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
                organization_id=a.organization_id,
                site_id=a.site_id,
                site_code=access.sites[a.site_id].code if a.site_id in access.sites else None,
            )
            for a in items
        ],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )
