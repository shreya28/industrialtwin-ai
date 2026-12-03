"""Audit log helper: one append-only row per important change."""

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.operations import AuditLog


def _plain(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "value"):  # enums
        return value.value
    return value


def audit(
    session: AsyncSession,
    *,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    at: datetime | None = None,
    site_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    fields: Mapping[str, Any] | None = None,
    **changes: Any,
) -> AuditLog:
    """Add an audit entry to the session (committed with the change it records).

    ``fields`` and ``changes`` values may be ``(old, new)`` pairs or single values. ``site_id`` and
    ``organization_id`` are filled by a database trigger from the entity when omitted.
    """
    plain: dict[str, Any] = {}
    for key, value in {**(fields or {}), **changes}.items():
        if isinstance(value, tuple):
            plain[key] = [_plain(v) for v in value]
        else:
            plain[key] = _plain(value)
    entry = AuditLog(
        id=uuid.uuid4(),
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor_id,
        changes=plain,
        site_id=site_id,
        organization_id=organization_id,
    )
    if at is not None:
        entry.at = at
    session.add(entry)
    return entry
