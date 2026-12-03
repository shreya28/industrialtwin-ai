"""Who is calling, and what they may reach (milestone 8).

Every API route except health and sign-in depends on ``current_access``: it authenticates
the session token (``Authorization: Bearer`` or the ``itw_session`` cookie) and loads the
caller's organization and visible sites. Routes then:

* filter queries to ``access.site_ids`` (lists never include other sites or organizations);
* load single records through ``scoped_asset`` / ``require_site``, which answer 404 for
  records outside the caller's sites so their existence is not revealed;
* check ``access.require(permission, site_id)`` before changing anything (403), and
  ``access.require_writable(site_id)`` so archived sites stay read-only (409).
"""

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.api.deps import SessionDep
from app.auth.permissions import ASSIGNABLE_ROLES, ORG_WIDE, ROLE_PERMISSIONS, Permission
from app.core.config import get_settings
from app.core.security import token_hash
from app.models import Asset, AuthSession, Organization, Site, SiteMembership, User
from app.models.operations import UserRole

SESSION_COOKIE = "itw_session"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_TOUCH_EVERY = timedelta(minutes=1)


@dataclass(frozen=True)
class SiteRef:
    id: uuid.UUID
    code: str
    name: str
    archived: bool


@dataclass
class Access:
    user: User
    organization: Organization
    sites: dict[uuid.UUID, SiteRef]  # every site the caller may see (archived included)
    session_id: uuid.UUID | None = None
    is_platform_org: bool = False
    permissions: frozenset[Permission] = field(init=False)

    def __post_init__(self) -> None:
        self.permissions = ROLE_PERMISSIONS[self.user.role]

    @property
    def role(self) -> UserRole:
        return self.user.role

    @property
    def site_ids(self) -> frozenset[uuid.UUID]:
        return frozenset(self.sites)

    @property
    def site_codes(self) -> frozenset[str]:
        return frozenset(s.code for s in self.sites.values())

    @property
    def is_org_admin(self) -> bool:
        return self.user.role is UserRole.ORG_ADMIN

    def can(self, permission: Permission, site_id: uuid.UUID | None = None) -> bool:
        if permission not in self.permissions:
            return False
        if permission is Permission.PLATFORM_CONTROL:
            return self.is_platform_org
        if permission in ORG_WIDE or site_id is None:
            return True
        return site_id in self.sites

    def require(self, permission: Permission, site_id: uuid.UUID | None = None) -> None:
        if not self.can(permission, site_id):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Your role does not allow this ({permission.value})",
            )

    def require_writable(self, site_id: uuid.UUID) -> None:
        site = self.sites.get(site_id)
        if site is not None and site.archived:
            raise HTTPException(
                status.HTTP_409_CONFLICT, f"Site {site.code} is archived and read-only"
            )

    def require_site(self, site_id: uuid.UUID) -> SiteRef:
        site = self.sites.get(site_id)
        if site is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Site not found")
        return site

    def site_filter(
        self, column: ColumnElement[uuid.UUID] | InstrumentedAttribute[uuid.UUID]
    ) -> ColumnElement[bool]:
        return column.in_(self.site_ids)

    def site_scope(self, site_id: uuid.UUID | None) -> frozenset[uuid.UUID]:
        """The sites a list should cover: one (checked) or all visible ones."""
        if site_id is None:
            return self.site_ids
        self.require_site(site_id)
        return frozenset({site_id})


async def load_sites(session: AsyncSession, user: User) -> dict[uuid.UUID, SiteRef]:
    stmt = select(Site.id, Site.code, Site.name, Site.archived_at).where(
        Site.organization_id == user.organization_id
    )
    if user.role is not UserRole.ORG_ADMIN:
        stmt = stmt.join(SiteMembership, SiteMembership.site_id == Site.id).where(
            SiteMembership.user_id == user.id
        )
    rows = await session.execute(stmt.order_by(Site.code))
    return {
        sid: SiteRef(sid, code, name, archived is not None) for sid, code, name, archived in rows
    }


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header and header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return None


def request_token(request: Request) -> str | None:
    """The session token a request carries (bearer header, else the session cookie)."""
    return _bearer(request) or request.cookies.get(SESSION_COOKIE) or None


async def access_from_token(session: AsyncSession, token: str) -> Access | None:
    """Resolve a session token to an Access, or None when it is not valid."""
    now = datetime.now(UTC)
    row = await session.execute(
        select(AuthSession, User, Organization)
        .join(User, User.id == AuthSession.user_id)
        .join(Organization, Organization.id == User.organization_id)
        .where(
            AuthSession.token_hash == token_hash(token),
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
    )
    found = row.first()
    if found is None:
        return None
    auth, user, org = found
    if not user.active or not user.password_hash:
        return None
    if auth.last_seen_at is None or now - auth.last_seen_at > _TOUCH_EVERY:
        auth.last_seen_at = now
        await session.commit()
    return Access(
        user=user,
        organization=org,
        sites=await load_sites(session, user),
        session_id=auth.id,
        is_platform_org=org.slug == get_settings().platform_org_slug,
    )


def origin_allowed(origin: str | None) -> bool:
    """Browsers send Origin on cross-site requests; only our own web origins may use the
    session cookie for changes (cross-site request forgery protection)."""
    return origin is None or origin in get_settings().cors_origin_list


async def current_access(request: Request, session: SessionDep) -> Access:
    token = _bearer(request)
    from_cookie = False
    if token is None:
        token = request.cookies.get(SESSION_COOKIE)
        from_cookie = token is not None
    if not token:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Sign in required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if (
        from_cookie
        and request.method not in _SAFE_METHODS
        and not origin_allowed(request.headers.get("origin"))
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cross-site request refused")
    access = await access_from_token(session, token)
    if access is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Session expired or revoked; sign in again",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return access


AccessDep = Annotated[Access, Depends(current_access)]


async def scoped_asset(session: AsyncSession, access: Access, asset_id: uuid.UUID) -> Asset:
    """A machine the caller may see; 404 otherwise (also for other organizations)."""
    asset = await session.get(Asset, asset_id)
    if asset is None or asset.site_id not in access.sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Machine not found")
    return asset


async def asset_site_ids(
    session: AsyncSession, asset_ids: set[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    if not asset_ids:
        return {}
    rows = await session.execute(select(Asset.id, Asset.site_id).where(Asset.id.in_(asset_ids)))
    return {aid: sid for aid, sid in rows}


async def scoped_record[R](
    session: AsyncSession, access: Access, model: type[R], record_id: uuid.UUID, label: str
) -> tuple[R, uuid.UUID]:
    """An alert, incident or work order on one of the caller's sites, with that site's id.
    404 otherwise, so records of other sites and organizations are indistinguishable from
    missing ones."""
    entity: Any = model  # alerts, incidents and work orders all have id and asset_id
    row = (
        await session.execute(
            select(entity, Asset.site_id)
            .join(Asset, Asset.id == entity.asset_id)
            .where(entity.id == record_id)
        )
    ).first()
    if row is None or row[1] not in access.sites:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{label} not found")
    return row[0], row[1]


async def check_assignee(
    session: AsyncSession,
    access: Access,
    assignee_id: uuid.UUID | None,
    site_id: uuid.UUID,
    assign_permission: Permission,
) -> None:
    """Assignees must be active people of the caller's organization whose role takes work
    and who can reach the site. Without the assign permission you may only take it yourself."""
    if assignee_id is None:
        return
    if assignee_id != access.user.id:
        access.require(assign_permission, site_id)
    user = await session.get(User, assignee_id)
    reachable = user is not None and (
        user.role is UserRole.ORG_ADMIN
        or await session.get(SiteMembership, (user.id, site_id)) is not None
    )
    if (
        user is None
        or user.organization_id != access.organization.id
        or not user.active
        or user.role not in ASSIGNABLE_ROLES
        or not reachable
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "assignee_id must be an active person who can work on this site",
        )
