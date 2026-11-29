import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import or_, select

from app.api.deps import PaginationDep, SessionDep, commit, get_or_404, paginate
from app.models import Site
from app.schemas.common import Page
from app.schemas.site import SiteCreate, SiteRead, SiteUpdate

router = APIRouter(prefix="/sites", tags=["sites"])

CONFLICT = "A site with this code already exists"
IN_USE = "Site still has assets; delete them first"


@router.get("", response_model=Page[SiteRead])
async def list_sites(
    session: SessionDep,
    page: PaginationDep,
    q: Annotated[str | None, Query(max_length=100, description="Search code or name")] = None,
) -> Page[SiteRead]:
    stmt = select(Site).order_by(Site.code)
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
async def create_site(body: SiteCreate, session: SessionDep) -> Site:
    site = Site(**body.model_dump())
    session.add(site)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(site)
    return site


@router.get("/{site_id}", response_model=SiteRead)
async def get_site(site_id: uuid.UUID, session: SessionDep) -> Site:
    return await get_or_404(session, Site, site_id)


@router.patch("/{site_id}", response_model=SiteRead)
async def update_site(site_id: uuid.UUID, body: SiteUpdate, session: SessionDep) -> Site:
    site = await get_or_404(session, Site, site_id)
    for field, value in body.changes().items():
        setattr(site, field, value)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(site)
    return site


@router.delete("/{site_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_site(site_id: uuid.UUID, session: SessionDep) -> Response:
    site = await get_or_404(session, Site, site_id)
    await session.delete(site)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
