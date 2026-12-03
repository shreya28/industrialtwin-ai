"""API keys for external applications (the public API).

* A key looks like ``itw_<prefix>_<secret>``. Only its SHA-256 hash is stored; the full key
  is shown once, when it is created. The prefix identifies it in lists and logs.
* A key belongs to one organization, carries scopes (what it may do) and either all sites or
  a list of sites (where). It can expire and be revoked; revoked and expired keys stop
  working immediately.
* Every keyed request is recorded in ``api_requests`` (by middleware in ``app.main``), which
  is also what the per-key, per-minute rate limit counts.

Keys never work on the internal API, and session tokens never work on the public API.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import SiteRef
from app.api.deps import SessionDep
from app.core.config import get_settings
from app.models import ApiKey, ApiRequest, Organization, Site

KEY_PREFIX = "itw_"
_TOUCH_EVERY = timedelta(minutes=1)


class Scope(StrEnum):
    MACHINES_READ = "machines:read"
    TELEMETRY_READ = "telemetry:read"
    TELEMETRY_WRITE = "telemetry:write"
    ALERTS_READ = "alerts:read"
    INCIDENTS_READ = "incidents:read"
    WORK_ORDERS_READ = "work_orders:read"
    ENVIRONMENT_READ = "environment:read"


SCOPE_HELP: dict[Scope, str] = {
    Scope.MACHINES_READ: "List machines, their sensors and current state",
    Scope.TELEMETRY_READ: "Read stored machine readings",
    Scope.TELEMETRY_WRITE: "Send machine readings (validated like MQTT telemetry)",
    Scope.ALERTS_READ: "List alerts",
    Scope.INCIDENTS_READ: "List incidents",
    Scope.WORK_ORDERS_READ: "List work orders",
    Scope.ENVIRONMENT_READ: "Read weather observations for sites",
}


def generate_key() -> tuple[str, str, str]:
    """A new key: (full key, prefix, hash). Show the full key once; store prefix and hash."""
    prefix = secrets.token_hex(5)
    full = f"{KEY_PREFIX}{prefix}_{secrets.token_urlsafe(32)}"
    return full, prefix, key_hash(full)


def key_hash(full_key: str) -> str:
    return hashlib.sha256(full_key.encode()).hexdigest()


def presented_key(request: Request) -> str | None:
    header = request.headers.get("x-api-key")
    if header:
        return header.strip() or None
    auth = request.headers.get("authorization")
    if auth and auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token.startswith(KEY_PREFIX):
            return token
    return None


@dataclass
class KeyAccess:
    key: ApiKey
    organization: Organization
    sites: dict[uuid.UUID, SiteRef]
    scopes: frozenset[Scope]

    @property
    def site_ids(self) -> frozenset[uuid.UUID]:
        return frozenset(self.sites)

    def require_site(self, site_id: uuid.UUID) -> SiteRef:
        site = self.sites.get(site_id)
        if site is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Site not found")
        return site

    def site_scope(self, site_id: uuid.UUID | None) -> frozenset[uuid.UUID]:
        if site_id is None:
            return self.site_ids
        self.require_site(site_id)
        return frozenset({site_id})


async def key_sites(session: AsyncSession, key: ApiKey) -> dict[uuid.UUID, SiteRef]:
    stmt = select(Site.id, Site.code, Site.name, Site.archived_at).where(
        Site.organization_id == key.organization_id
    )
    if not key.all_sites:
        wanted = [uuid.UUID(s) for s in key.site_ids]
        if not wanted:
            return {}
        stmt = stmt.where(Site.id.in_(wanted))
    rows = await session.execute(stmt.order_by(Site.code))
    return {sid: SiteRef(sid, code, name, arch is not None) for sid, code, name, arch in rows}


def _unauthorized(detail: str = "Invalid, expired or revoked API key") -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": 'Bearer realm="api"'}
    )


async def key_access(request: Request, session: SessionDep) -> KeyAccess:
    full = presented_key(request)
    if not full:
        raise _unauthorized("API key required (X-API-Key header or Bearer itw_...)")
    now = datetime.now(UTC)
    row = (
        await session.execute(
            select(ApiKey, Organization)
            .join(Organization, Organization.id == ApiKey.organization_id)
            .where(ApiKey.key_hash == key_hash(full))
        )
    ).first()
    if row is None:
        raise _unauthorized()
    key, org = row
    if key.revoked_at is not None or (key.expires_at is not None and key.expires_at <= now):
        raise _unauthorized()
    request.state.api_key_id = key.id  # the request log attributes the call to this key

    limit = min(
        key.rate_limit_per_minute or get_settings().api_key_requests_per_minute,
        get_settings().api_key_requests_per_minute,
    )
    window_start = now - timedelta(minutes=1)
    # Count and claim a slot atomically: concurrent requests with the same key queue on a
    # transaction-scoped advisory lock, and the request's log row (its slot) is written
    # before it runs, so parallel bursts cannot all slip under the limit.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:k)"),
        {"k": int.from_bytes(key.id.bytes[:8], "big", signed=True)},
    )
    recent = await session.scalar(
        select(func.count())
        .select_from(ApiRequest)
        .where(ApiRequest.api_key_id == key.id, ApiRequest.at > window_start)
    )
    if (recent or 0) >= limit:
        oldest = await session.scalar(
            select(func.min(ApiRequest.at)).where(
                ApiRequest.api_key_id == key.id, ApiRequest.at > window_start
            )
        )
        retry = 60 if oldest is None else max(1, int(60 - (now - oldest).total_seconds()) + 1)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Rate limit of {limit} requests per minute reached",
            headers={"Retry-After": str(retry)},
        )

    slot = ApiRequest(
        api_key_id=key.id,
        at=now,
        method=request.method[:8],
        path=request.url.path[:300],
        status_code=0,  # filled in when the response is sent
        duration_ms=0,
        client_ip=request.client.host[:64] if request.client else None,
    )
    session.add(slot)
    if key.last_used_at is None or now - key.last_used_at > _TOUCH_EVERY:
        key.last_used_at = now
    await session.commit()  # releases the lock
    request.state.api_request_row = slot.id
    scopes = frozenset(Scope(s) for s in key.scopes if s in Scope._value2member_map_)
    return KeyAccess(key, org, await key_sites(session, key), scopes)


KeyAccessDep = Annotated[KeyAccess, Depends(key_access)]


def require_scope(scope: Scope) -> object:
    async def check(access: KeyAccessDep) -> KeyAccess:
        if scope not in access.scopes:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, f"This API key lacks the {scope.value} scope"
            )
        return access

    return Depends(check)


async def record_request(
    session: AsyncSession,
    *,
    row_id: int | None = None,
    api_key_id: uuid.UUID,
    method: str,
    path: str,
    status_code: int,
    duration_ms: int,
    client_ip: str | None,
) -> None:
    if row_id is not None:  # the slot claimed by key_access
        await session.execute(
            update(ApiRequest)
            .where(ApiRequest.id == row_id)
            .values(status_code=status_code, duration_ms=duration_ms)
        )
        await session.commit()
        return
    session.add(
        ApiRequest(
            api_key_id=api_key_id,
            method=method[:8],
            path=path[:300],
            status_code=status_code,
            duration_ms=duration_ms,
            client_ip=client_ip[:64] if client_ip else None,
        )
    )
    await session.commit()
