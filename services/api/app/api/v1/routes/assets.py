import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import or_, select

from app.api.access import AccessDep, scoped_asset
from app.api.deps import PaginationDep, SessionDep, commit, paginate
from app.auth.permissions import Permission
from app.models import Asset, AssetStatus, AssetType
from app.operations.audit import audit
from app.schemas.asset import AssetCreate, AssetRead, AssetUpdate
from app.schemas.common import Page

router = APIRouter(prefix="/assets", tags=["assets"])

CONFLICT = "An asset with this tag already exists at this site"
IN_USE = "Asset still has sensors; remove them first (or set status to decommissioned)"


@router.get("", response_model=Page[AssetRead])
async def list_assets(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    site_id: uuid.UUID | None = None,
    asset_type: AssetType | None = None,
    status_: Annotated[AssetStatus | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=100, description="Search tag or name")] = None,
) -> Page[AssetRead]:
    stmt = (
        select(Asset)
        .where(Asset.site_id.in_(access.site_scope(site_id)))
        .order_by(Asset.tag, Asset.id)
    )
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
async def create_asset(body: AssetCreate, session: SessionDep, access: AccessDep) -> Asset:
    if body.site_id not in access.sites:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "site_id does not exist")
    access.require(Permission.MACHINES_CONFIGURE, body.site_id)
    access.require_writable(body.site_id)
    asset = Asset(id=uuid.uuid4(), **body.model_dump())
    session.add(asset)
    audit(
        session,
        action="asset.created",
        entity_type="asset",
        entity_id=asset.id,
        actor_id=access.user.id,
        site_id=asset.site_id,
        tag=asset.tag,
        asset_type=asset.asset_type,
    )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(asset)
    return asset


@router.get("/{asset_id}", response_model=AssetRead)
async def get_asset(asset_id: uuid.UUID, session: SessionDep, access: AccessDep) -> Asset:
    return await scoped_asset(session, access, asset_id)


@router.patch("/{asset_id}", response_model=AssetRead)
async def update_asset(
    asset_id: uuid.UUID, body: AssetUpdate, session: SessionDep, access: AccessDep
) -> Asset:
    asset = await scoped_asset(session, access, asset_id)
    access.require(Permission.MACHINES_CONFIGURE, asset.site_id)
    access.require_writable(asset.site_id)
    diff = {k: (getattr(asset, k), v) for k, v in body.changes().items() if getattr(asset, k) != v}
    for field, (_, value) in diff.items():
        setattr(asset, field, value)
    if diff:
        audit(
            session,
            action="asset.updated",
            entity_type="asset",
            entity_id=asset.id,
            actor_id=access.user.id,
            site_id=asset.site_id,
            fields=diff,
        )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(asset)
    return asset


@router.delete("/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset(asset_id: uuid.UUID, session: SessionDep, access: AccessDep) -> Response:
    asset = await scoped_asset(session, access, asset_id)
    access.require(Permission.MACHINES_CONFIGURE, asset.site_id)
    access.require_writable(asset.site_id)
    audit(
        session,
        action="asset.deleted",
        entity_type="asset",
        entity_id=asset.id,
        actor_id=access.user.id,
        site_id=asset.site_id,
        tag=asset.tag,
    )
    await session.delete(asset)
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
