import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import or_, select

from app.api.deps import PaginationDep, SessionDep, commit, get_or_404, paginate
from app.models import Asset, AssetStatus, AssetType, Site
from app.schemas.asset import AssetCreate, AssetRead, AssetUpdate
from app.schemas.common import Page

router = APIRouter(prefix="/assets", tags=["assets"])

CONFLICT = "An asset with this tag already exists at this site"
IN_USE = "Asset still has sensors; remove them first (or set status to decommissioned)"


@router.get("", response_model=Page[AssetRead])
async def list_assets(
    session: SessionDep,
    page: PaginationDep,
    site_id: uuid.UUID | None = None,
    asset_type: AssetType | None = None,
    status_: Annotated[AssetStatus | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search tag or name")] = None,
) -> Page[AssetRead]:
    stmt = select(Asset).order_by(Asset.tag, Asset.id)
    if site_id:
        stmt = stmt.where(Asset.site_id == site_id)
    if asset_type:
        stmt = stmt.where(Asset.asset_type == asset_type)
    if status_:
        stmt = stmt.where(Asset.status == status_)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Asset.tag.ilike(pattern), Asset.name.ilike(pattern)))
    items, total = await paginate(session, stmt, page)
    return Page(
        items=[AssetRead.model_validate(a) for a in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post("", response_model=AssetRead, status_code=status.HTTP_201_CREATED)
async def create_asset(body: AssetCreate, session: SessionDep) -> Asset:
    if await session.get(Site, body.site_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "site_id does not exist")
    asset = Asset(**body.model_dump())
    session.add(asset)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(asset)
    return asset


@router.get("/{asset_id}", response_model=AssetRead)
async def get_asset(asset_id: uuid.UUID, session: SessionDep) -> Asset:
    return await get_or_404(session, Asset, asset_id)


@router.patch("/{asset_id}", response_model=AssetRead)
async def update_asset(asset_id: uuid.UUID, body: AssetUpdate, session: SessionDep) -> Asset:
    asset = await get_or_404(session, Asset, asset_id)
    for field, value in body.changes().items():
        setattr(asset, field, value)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(asset)
    return asset


@router.delete("/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset(asset_id: uuid.UUID, session: SessionDep) -> Response:
    asset = await get_or_404(session, Asset, asset_id)
    await session.delete(asset)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
