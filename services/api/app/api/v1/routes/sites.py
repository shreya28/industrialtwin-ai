"""Sites of the caller's organization (milestone 1; access control and archiving in 8).

Organization admins create, archive, restore and delete sites. Site managers edit the
sites they manage (everything but the code, which telemetry topics use). Everyone else
reads the sites they have access to. Archived sites keep their history, are read-only and
stop accepting telemetry.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import or_, select

from app.api.access import AccessDep
from app.api.deps import PaginationDep, SessionDep, commit, get_or_404, paginate
from app.auth.permissions import Permission
from app.models import Site
from app.operations.audit import audit
from app.schemas.common import Page
from app.schemas.site import SiteCreate, SiteRead, SiteUpdate
from app.telemetry.runtime import RuntimeDep

router = APIRouter(prefix="/sites", tags=["sites"])

CONFLICT = "A site with this code already exists"
IN_USE = "Site still has assets; delete them first, or archive the site"


async def _site(session: SessionDep, access: AccessDep, site_id: uuid.UUID) -> Site:
    access.require_site(site_id)
    return await get_or_404(session, Site, site_id)


@router.get("", response_model=Page[SiteRead])
async def list_sites(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    q: Annotated[str | None, Query(max_length=100, description="Search code or name")] = None,
    include_archived: bool = False,
) -> Page[SiteRead]:
    stmt = select(Site).where(access.site_filter(Site.id)).order_by(Site.code)
    if not include_archived:
        stmt = stmt.where(Site.archived_at.is_(None))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Site.code.ilike(pattern), Site.name.ilike(pattern)))
    items, total = await paginate(session, stmt, page)
    return Page(
        items=[SiteRead.model_validate(s) for s in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post("", response_model=SiteRead, status_code=status.HTTP_201_CREATED)
async def create_site(body: SiteCreate, session: SessionDep, access: AccessDep) -> Site:
    access.require(Permission.ORG_MANAGE)
    site = Site(id=uuid.uuid4(), organization_id=access.organization.id, **body.model_dump())
    session.add(site)
    audit(
        session,
        action="site.created",
        entity_type="site",
        entity_id=site.id,
        actor_id=access.user.id,
        site_id=site.id,
        organization_id=access.organization.id,
        code=site.code,
        name=site.name,
    )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(site)
    return site


@router.get("/{site_id}", response_model=SiteRead)
async def get_site(site_id: uuid.UUID, session: SessionDep, access: AccessDep) -> Site:
    return await _site(session, access, site_id)


@router.patch("/{site_id}", response_model=SiteRead)
async def update_site(
    site_id: uuid.UUID, body: SiteUpdate, session: SessionDep, access: AccessDep
) -> Site:
    site = await _site(session, access, site_id)
    access.require(Permission.SITE_EDIT, site.id)
    access.require_writable(site.id)
    changes = body.changes()
    if "code" in changes and changes["code"] != site.code:
        # Telemetry topics name the site by code: only admins may change it.
        access.require(Permission.ORG_MANAGE)
    diff = {k: (getattr(site, k), v) for k, v in changes.items() if getattr(site, k) != v}
    for field, (_, value) in diff.items():
        setattr(site, field, value)
    if diff:
        audit(
            session,
            action="site.updated",
            entity_type="site",
            entity_id=site.id,
            actor_id=access.user.id,
            site_id=site.id,
            organization_id=access.organization.id,
            fields=diff,
        )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(site)
    return site


async def _set_archived(
    site_id: uuid.UUID, archived: bool, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> Site:
    access.require(Permission.ORG_MANAGE)
    site = await _site(session, access, site_id)
    if (site.archived_at is not None) == archived:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"Site is already {'archived' if archived else 'active'}"
        )
    site.archived_at = datetime.now(UTC) if archived else None
    audit(
        session,
        action="site.archived" if archived else "site.restored",
        entity_type="site",
        entity_id=site.id,
        actor_id=access.user.id,
        site_id=site.id,
        organization_id=access.organization.id,
    )
    await session.commit()
    await session.refresh(site)
    # Archived sites stop accepting telemetry: reload the ingest whitelist now.
    await runtime.registry.refresh()
    return site


@router.post("/{site_id}/archive", response_model=SiteRead)
async def archive_site(
    site_id: uuid.UUID, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> Site:
    return await _set_archived(site_id, True, session, access, runtime)


@router.post("/{site_id}/restore", response_model=SiteRead)
async def restore_site(
    site_id: uuid.UUID, session: SessionDep, access: AccessDep, runtime: RuntimeDep
) -> Site:
    return await _set_archived(site_id, False, session, access, runtime)


@router.delete("/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_site(site_id: uuid.UUID, session: SessionDep, access: AccessDep) -> Response:
    access.require(Permission.ORG_MANAGE)
    site = await _site(session, access, site_id)
    audit(
        session,
        action="site.deleted",
        entity_type="site",
        entity_id=site.id,
        actor_id=access.user.id,
        site_id=site.id,
        organization_id=access.organization.id,
        code=site.code,
    )
    await session.delete(site)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
