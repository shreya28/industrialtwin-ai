"""The acting user (milestone 7).

There is no authentication yet. The web app sends the person it is acting as in the
``X-Acting-User`` header; it is used to attribute changes (audit log, timelines) and to
select whose notifications to show. It is **asserted by the client and not verified**, so it
is not an access control. Authentication will replace the header with a token's identity
without changing how routes use ``ActorDep``.
"""

import uuid
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from app.api.deps import SessionDep
from app.models.operations import User

ACTING_USER_HEADER = "X-Acting-User"


async def acting_user(
    session: SessionDep,
    x_acting_user: Annotated[
        uuid.UUID | None,
        Header(description="Id of the user the client acts as (not authenticated)"),
    ] = None,
) -> User | None:
    if x_acting_user is None:
        return None
    user = await session.get(User, x_acting_user)
    if user is None or not user.active:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{ACTING_USER_HEADER} is not an active user",
        )
    return user


ActorDep = Annotated[User | None, Depends(acting_user)]


def require_actor(user: User | None) -> User:
    if user is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"{ACTING_USER_HEADER} header required: choose who you are acting as",
        )
    return user


def actor_id(user: User | None) -> uuid.UUID | None:
    return user.id if user is not None else None
