"""Sign-in sessions, invitations and the helpers the auth and member routes share."""

import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Response, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import SESSION_COOKIE, Access
from app.auth.permissions import ROLE_LABEL, ROLE_PERMISSIONS, Permission
from app.core.config import get_settings
from app.core.security import new_token, token_hash
from app.models import AuthSession, Invitation, Organization, SiteMembership, User
from app.models.operations import UserRole
from app.schemas.auth import MeOut, MeUser, OrganizationOut, SiteAccessOut

# --- sessions ------------------------------------------------------------------------------


async def start_session(
    session: AsyncSession, user: User, user_agent: str | None
) -> tuple[str, datetime]:
    token = new_token()
    expires = datetime.now(UTC) + timedelta(hours=get_settings().session_ttl_hours)
    session.add(
        AuthSession(
            id=uuid.uuid4(),
            user_id=user.id,
            token_hash=token_hash(token),
            expires_at=expires,
            user_agent=(user_agent or "")[:200] or None,
        )
    )
    user.last_login_at = datetime.now(UTC)
    return token, expires


def set_session_cookie(response: Response, token: str, expires: datetime) -> None:
    settings = get_settings()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int((expires - datetime.now(UTC)).total_seconds()),
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


async def revoke_sessions(
    session: AsyncSession, user_id: uuid.UUID, *, except_id: uuid.UUID | None = None
) -> None:
    stmt = (
        update(AuthSession)
        .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    if except_id is not None:
        stmt = stmt.where(AuthSession.id != except_id)
    await session.execute(stmt)


# --- failed sign-in throttle (per API process) ----------------------------------------------


@dataclass
class _Failures:
    count: int
    first_at: float


class LoginThrottle:
    """Slows password guessing: locks out an email after ``LOGIN_MAX_FAILURES`` wrong
    passwords, and a client address after ``LOGIN_MAX_FAILURES_PER_IP`` (which catches
    password spraying across many accounts), each for ``LOGIN_LOCKOUT_S``.

    In-memory, so each API process counts on its own; it slows guessing rather than
    stopping a distributed attack (see Known limitations). The table is bounded.
    """

    MAX_ENTRIES = 50_000

    def __init__(self) -> None:
        self._failures: dict[str, _Failures] = {}

    @staticmethod
    def _keys(email: str, ip: str | None) -> list[tuple[str, int]]:
        settings = get_settings()
        keys = [(f"email:{email}", settings.login_max_failures)]
        if ip:
            keys.append((f"ip:{ip}", settings.login_max_failures_per_ip))
        return keys

    def check(self, email: str, ip: str | None = None) -> None:
        lockout = get_settings().login_lockout_s
        now = time.monotonic()
        for key, limit in self._keys(email, ip):
            entry = self._failures.get(key)
            if entry is None:
                continue
            if now - entry.first_at > lockout:
                del self._failures[key]
                continue
            if entry.count >= limit:
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "Too many failed sign-ins; try again in a few minutes",
                )

    def reset(self) -> None:
        self._failures.clear()

    def _prune(self) -> None:
        lockout = get_settings().login_lockout_s
        now = time.monotonic()
        for key in [k for k, e in self._failures.items() if now - e.first_at > lockout]:
            del self._failures[key]
        while len(self._failures) >= self.MAX_ENTRIES:  # still full: drop the oldest
            del self._failures[min(self._failures, key=lambda k: self._failures[k].first_at)]

    def failed(self, email: str, ip: str | None = None) -> None:
        if len(self._failures) >= self.MAX_ENTRIES:
            self._prune()
        for key, _ in self._keys(email, ip):
            entry = self._failures.get(key)
            if entry is None:
                self._failures[key] = _Failures(1, time.monotonic())
            else:
                entry.count += 1

    def succeeded(self, email: str) -> None:
        # Only the account's counter: a correct password says nothing about the other
        # accounts guessed from the same address.
        self._failures.pop(f"email:{email}", None)


login_throttle = LoginThrottle()


# --- invitations -------------------------------------------------------------------------


async def issue_invitation(
    session: AsyncSession, user: User, *, invited_by: User | None
) -> tuple[str, Invitation]:
    """Revoke pending invitations for the user and create a fresh one."""
    now = datetime.now(UTC)
    await session.execute(
        update(Invitation)
        .where(
            Invitation.user_id == user.id,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    token = new_token()
    invitation = Invitation(
        id=uuid.uuid4(),
        organization_id=user.organization_id,
        user_id=user.id,
        token_hash=token_hash(token),
        role=user.role,
        invited_by_id=invited_by.id if invited_by else None,
        expires_at=now + timedelta(hours=get_settings().invitation_ttl_hours),
    )
    session.add(invitation)
    return token, invitation


def invitation_url(token: str) -> str:
    return f"{get_settings().web_base_url.rstrip('/')}/invite?token={token}"


async def pending_invitation(session: AsyncSession, token: str) -> Invitation | None:
    return await session.scalar(
        select(Invitation).where(
            Invitation.token_hash == token_hash(token),
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > datetime.now(UTC),
        )
    )


# --- memberships -------------------------------------------------------------------------


async def membership_map(
    session: AsyncSession, user_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    ids = list(user_ids)
    result: dict[uuid.UUID, set[uuid.UUID]] = {i: set() for i in ids}
    if ids:
        rows = await session.execute(
            select(SiteMembership.user_id, SiteMembership.site_id).where(
                SiteMembership.user_id.in_(ids)
            )
        )
        for uid, sid in rows:
            result[uid].add(sid)
    return result


async def set_memberships(
    session: AsyncSession, user_id: uuid.UUID, site_ids: set[uuid.UUID]
) -> None:
    current = (await membership_map(session, [user_id]))[user_id]
    for sid in current - site_ids:
        member = await session.get(SiteMembership, (user_id, sid))
        if member is not None:
            await session.delete(member)
    for sid in site_ids - current:
        session.add(SiteMembership(user_id=user_id, site_id=sid))


# --- the current user --------------------------------------------------------------------


def me_out(access: Access) -> MeOut:
    user = access.user
    perms = sorted(
        (
            p
            for p in ROLE_PERMISSIONS[user.role]
            if p is not Permission.PLATFORM_CONTROL or access.is_platform_org
        ),
        key=lambda p: p.value,
    )
    return MeOut(
        user=MeUser(
            id=user.id,
            name=user.name,
            email=user.email,
            role=user.role,
            role_label=ROLE_LABEL[user.role],
        ),
        organization=OrganizationOut(
            id=access.organization.id,
            slug=access.organization.slug,
            name=access.organization.name,
        ),
        permissions=perms,
        all_sites=user.role is UserRole.ORG_ADMIN,
        sites=[
            SiteAccessOut(id=s.id, code=s.code, name=s.name, archived=s.archived)
            for s in access.sites.values()
        ],
        is_platform_org=access.is_platform_org,
    )


async def platform_organization(session: AsyncSession) -> Organization:
    """The organization that owns the built-in simulator fleet (created on first use)."""
    slug = get_settings().platform_org_slug
    org = await session.scalar(select(Organization).where(Organization.slug == slug))
    if org is None:
        org = Organization(slug=slug, name="Default organization")
        session.add(org)
        await session.flush()
    return org
