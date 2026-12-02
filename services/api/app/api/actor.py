"""The signed-in user (milestone 8; in milestone 7 this was an unverified header).

``ActorDep`` is the authenticated user behind the request; routes use it to attribute
changes (audit log, timelines) and to pick whose notifications to show. What the user may
do is checked separately with ``AccessDep`` (``app.api.access``).
"""

import uuid
from typing import Annotated

from fastapi import Depends

from app.api.access import Access, current_access
from app.models.operations import User


async def current_user(access: Annotated[Access, Depends(current_access)]) -> User:
    return access.user


ActorDep = Annotated[User, Depends(current_user)]


def require_actor(user: User) -> User:
    return user


def actor_id(user: User | None) -> uuid.UUID | None:
    return user.id if user is not None else None
