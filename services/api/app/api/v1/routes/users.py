"""Organization members and invitations (milestone 8).

Who may manage whom:

* organization admins manage everyone in their organization;
* site managers invite and manage maintenance engineers, operators and viewers, and only
  on their own sites (every site of the person they manage must be one of theirs);
* nobody changes their own role, sites or active state, and the last active organization
  admin cannot be demoted or deactivated.

Everyone signed in can list the people who share a site with them (to pick assignees);
site lists are cut to the sites the caller can see.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import Access, AccessDep
from app.api.deps import PaginationDep, SessionDep, commit, paginate
from app.auth.permissions import ASSIGNABLE_ROLES, ROLE_LABEL, Permission, can_grant
from app.auth.service import (
    invitation_url,
    issue_invitation,
    membership_map,
    revoke_sessions,
    set_memberships,
)
from app.models import Invitation, SiteMembership, User
from app.models.operations import UserRole
from app.operations.audit import audit
from app.schemas.auth import (
    InviteRequest,
    InviteResult,
    MemberRead,
    MemberUpdate,
    UserStatus,
)
from app.schemas.common import Page

router = APIRouter(prefix="/users", tags=["users"])

CONFLICT = "Someone with this email already has an account"
IN_USE = "User is referenced by other records"


def _visible_sites(access: Access, user: User, sites: set[uuid.UUID]) -> set[uuid.UUID]:
    if user.role is UserRole.ORG_ADMIN:
        return set(access.site_ids)
    return sites & access.site_ids


def can_manage(access: Access, target: User, target_sites: set[uuid.UUID]) -> bool:
    if target.id == access.user.id or target.organization_id != access.organization.id:
        return False
    if access.can(Permission.USERS_MANAGE_ALL):
        return True
    if not access.can(Permission.USERS_INVITE) or not can_grant(access.role, target.role):
        return False
    managed = {s for s, ref in access.sites.items() if not ref.archived}
    return bool(target_sites) and target_sites <= managed


async def _pending_invites(
    session: AsyncSession, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, datetime]:
    if not user_ids:
        return {}
    rows = await session.execute(
        select(Invitation.user_id, func.max(Invitation.expires_at))
        .where(
            Invitation.user_id.in_(user_ids),
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > datetime.now(UTC),
        )
        .group_by(Invitation.user_id)
    )
    return {user_id: expires for user_id, expires in rows.all()}


async def _members(session: AsyncSession, access: Access, users: list[User]) -> list[MemberRead]:
    sites = await membership_map(session, [u.id for u in users])
    invites = await _pending_invites(session, [u.id for u in users])
    return [
        MemberRead(
            id=u.id,
            name=u.name,
            email=u.email,
            role=u.role,
            role_label=ROLE_LABEL[u.role],
            status=u.status,
            site_ids=sorted(_visible_sites(access, u, sites[u.id]), key=str),
            all_sites=u.role is UserRole.ORG_ADMIN,
            last_login_at=u.last_login_at,
            created_at=u.created_at,
            invitation_expires_at=invites.get(u.id),
            can_manage=can_manage(access, u, sites[u.id]),
        )
        for u in users
    ]


async def _member(session: AsyncSession, access: Access, user: User) -> MemberRead:
    return (await _members(session, access, [user]))[0]


async def _visible_user(session: AsyncSession, access: Access, user_id: uuid.UUID) -> User:
    """A user the caller may see: same organization and (unless admin) a shared site."""
    user = await session.get(User, user_id)
    if user is None or user.organization_id != access.organization.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if access.is_org_admin or user.id == access.user.id or user.role is UserRole.ORG_ADMIN:
        return user
    sites = (await membership_map(session, [user.id]))[user.id]
    if not sites & access.site_ids:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return user


def _status_filter(value: UserStatus) -> Any:
    if value == "deactivated":
        return User.active.is_(False)
    if value == "invited":
        return User.active.is_(True) & User.password_hash.is_(None)
    return User.active.is_(True) & User.password_hash.is_not(None)


@router.get("", response_model=Page[MemberRead])
async def list_users(
    session: SessionDep,
    access: AccessDep,
    page: PaginationDep,
    site_id: Annotated[
        uuid.UUID | None, Query(description="Only people who can reach this site")
    ] = None,
    role: UserRole | None = None,
    status_: Annotated[UserStatus | None, Query(alias="status")] = None,
    assignable: Annotated[
        bool, Query(description="Only active people whose role can take incidents/work orders")
    ] = False,
    q: Annotated[str | None, Query(max_length=100, description="Search name or email")] = None,
) -> Page[MemberRead]:
    sites = access.site_scope(site_id)
    member_of = exists().where(SiteMembership.user_id == User.id, SiteMembership.site_id.in_(sites))
    stmt = select(User).where(User.organization_id == access.organization.id)
    if site_id is not None or not access.is_org_admin:
        stmt = stmt.where(or_(User.role == UserRole.ORG_ADMIN, member_of))
    if role:
        stmt = stmt.where(User.role == role)
    if status_:
        stmt = stmt.where(_status_filter(status_))
    if assignable:
        stmt = stmt.where(User.active.is_(True), User.role.in_(ASSIGNABLE_ROLES))
    if q:
        stmt = stmt.where(or_(User.name.ilike(f"%{q}%"), User.email.ilike(f"%{q}%")))
    items, total = await paginate(session, stmt.order_by(User.name, User.id), page)
    return Page(
        items=await _members(session, access, items),
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/{user_id}", response_model=MemberRead)
async def get_user(user_id: uuid.UUID, session: SessionDep, access: AccessDep) -> MemberRead:
    return await _member(session, access, await _visible_user(session, access, user_id))


def _check_sites(access: Access, role: UserRole, site_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    wanted = set(site_ids)
    if role is UserRole.ORG_ADMIN:
        return set()  # admins reach every site; memberships are not used
    if not wanted:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose at least one site for this role"
        )
    for sid in wanted:
        ref = access.require_site(sid)
        if ref.archived:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Site {ref.code} is archived")
    return wanted


def _check_grant(access: Access, role: UserRole) -> None:
    if not (access.can(Permission.USERS_MANAGE_ALL) or access.can(Permission.USERS_INVITE)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role cannot manage people")
    if not access.can(Permission.USERS_MANAGE_ALL) and not can_grant(access.role, role):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"Your role cannot give the {ROLE_LABEL[role]} role"
        )


@router.post("/invitations", response_model=InviteResult, status_code=status.HTTP_201_CREATED)
async def invite_user(body: InviteRequest, session: SessionDep, access: AccessDep) -> InviteResult:
    _check_grant(access, body.role)
    site_ids = _check_sites(access, body.role, body.site_ids)
    if await session.scalar(select(User.id).where(func.lower(User.email) == body.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, CONFLICT)
    user = User(
        id=uuid.uuid4(),
        organization_id=access.organization.id,
        name=body.name,
        email=body.email,
        role=body.role,
        active=True,
    )
    session.add(user)
    await session.flush()
    for sid in site_ids:
        session.add(SiteMembership(user_id=user.id, site_id=sid))
    token, invitation = await issue_invitation(session, user, invited_by=access.user)
    audit(
        session,
        action="user.invited",
        entity_type="user",
        entity_id=user.id,
        actor_id=access.user.id,
        organization_id=access.organization.id,
        email=user.email,
        role=body.role,
        sites=sorted(access.sites[s].code for s in site_ids),
    )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(user)
    return InviteResult(
        user=await _member(session, access, user),
        invitation_url=invitation_url(token),
        expires_at=invitation.expires_at,
    )


async def _managed_user(session: AsyncSession, access: Access, user_id: uuid.UUID) -> User:
    user = await _visible_user(session, access, user_id)
    sites = (await membership_map(session, [user.id]))[user.id]
    if not can_manage(access, user, sites):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You cannot change yourself here"
            if user.id == access.user.id
            else "Your role cannot manage this person",
        )
    return user


@router.post("/{user_id}/invitation", response_model=InviteResult)
async def reissue_invitation(
    user_id: uuid.UUID, session: SessionDep, access: AccessDep
) -> InviteResult:
    """A new invitation link for someone who has not set a password yet."""
    user = await _managed_user(session, access, user_id)
    if user.status != "invited":
        raise HTTPException(status.HTTP_409_CONFLICT, "This person has already signed up")
    token, invitation = await issue_invitation(session, user, invited_by=access.user)
    audit(
        session,
        action="user.invitation_reissued",
        entity_type="user",
        entity_id=user.id,
        actor_id=access.user.id,
        organization_id=access.organization.id,
    )
    await session.commit()
    await session.refresh(user)
    return InviteResult(
        user=await _member(session, access, user),
        invitation_url=invitation_url(token),
        expires_at=invitation.expires_at,
    )


@router.delete("/{user_id}/invitation", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(user_id: uuid.UUID, session: SessionDep, access: AccessDep) -> Response:
    user = await _managed_user(session, access, user_id)
    result = await session.execute(
        update(Invitation)
        .where(
            Invitation.user_id == user.id,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )
    if result.rowcount:  # type: ignore[attr-defined]
        audit(
            session,
            action="user.invitation_revoked",
            entity_type="user",
            entity_id=user.id,
            actor_id=access.user.id,
            organization_id=access.organization.id,
        )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _active_admins(session: AsyncSession, org_id: uuid.UUID) -> int:
    return (
        await session.scalar(
            select(func.count()).where(
                User.organization_id == org_id,
                User.role == UserRole.ORG_ADMIN,
                User.active.is_(True),
            )
        )
    ) or 0


@router.patch("/{user_id}", response_model=MemberRead)
async def update_user(
    user_id: uuid.UUID, body: MemberUpdate, session: SessionDep, access: AccessDep
) -> MemberRead:
    changes = body.changes()
    only_own_name = user_id == access.user.id and set(changes) <= {"name"}
    user = access.user if only_own_name else await _managed_user(session, access, user_id)
    org = access.organization.id

    if "name" in changes and changes["name"] != user.name:
        audit(
            session,
            action="user.renamed",
            entity_type="user",
            entity_id=user.id,
            actor_id=access.user.id,
            organization_id=org,
            name=(user.name, changes["name"]),
        )
        user.name = changes["name"]

    new_role: UserRole = changes.get("role") or user.role
    losing_admin = user.role is UserRole.ORG_ADMIN and (
        new_role is not UserRole.ORG_ADMIN or changes.get("active") is False
    )
    if losing_admin and user.active and await _active_admins(session, org) <= 1:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The organization needs at least one active admin"
        )

    if new_role is not user.role:
        _check_grant(access, new_role)
        audit(
            session,
            action="user.role_changed",
            entity_type="user",
            entity_id=user.id,
            actor_id=access.user.id,
            organization_id=org,
            role=(user.role, new_role),
        )
        user.role = new_role

    if "site_ids" in changes or (new_role is not UserRole.ORG_ADMIN and "role" in changes):
        requested = changes.get("site_ids")
        current = (await membership_map(session, [user.id]))[user.id]
        wanted = _check_sites(
            access, new_role, requested if requested is not None else list(current)
        )
        if wanted != current:
            await set_memberships(session, user.id, wanted)
            audit(
                session,
                action="user.sites_changed",
                entity_type="user",
                entity_id=user.id,
                actor_id=access.user.id,
                organization_id=org,
                sites=(
                    sorted(access.sites[s].code for s in current if s in access.sites),
                    sorted(access.sites[s].code for s in wanted),
                ),
            )

    if "active" in changes and changes["active"] != user.active:
        user.active = changes["active"]
        if not user.active:
            await revoke_sessions(session, user.id)
            await session.execute(
                update(Invitation)
                .where(Invitation.user_id == user.id, Invitation.accepted_at.is_(None))
                .values(revoked_at=datetime.now(UTC))
            )
        audit(
            session,
            action="user.activated" if user.active else "user.deactivated",
            entity_type="user",
            entity_id=user.id,
            actor_id=access.user.id,
            organization_id=org,
        )

    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(user)
    return await _member(session, access, user)
