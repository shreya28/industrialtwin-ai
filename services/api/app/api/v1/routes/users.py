"""People who can be assigned incidents and work orders (milestone 7).

Not accounts: there is no login. Users are deactivated, never deleted, so history that
names them stays intact.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, status
from sqlalchemy import or_, select

from app.api.actor import ActorDep, actor_id
from app.api.deps import PaginationDep, SessionDep, commit, get_or_404, paginate
from app.models.operations import User, UserRole
from app.operations.audit import audit
from app.schemas.common import Page
from app.schemas.operations import UserCreate, UserRead, UserUpdate

router = APIRouter(prefix="/users", tags=["users"])

CONFLICT = "A user with this email already exists"
IN_USE = "User is referenced by other records"


@router.get("", response_model=Page[UserRead])
async def list_users(
    session: SessionDep,
    page: PaginationDep,
    role: UserRole | None = None,
    active: bool | None = None,
    q: Annotated[str | None, Query(max_length=100, description="Search name or email")] = None,
) -> Page[UserRead]:
    stmt = select(User).order_by(User.name, User.id)
    if role:
        stmt = stmt.where(User.role == role)
    if active is not None:
        stmt = stmt.where(User.active.is_(active))
    if q:
        stmt = stmt.where(or_(User.name.ilike(f"%{q}%"), User.email.ilike(f"%{q}%")))
    items, total = await paginate(session, stmt, page)
    return Page(
        items=[UserRead.model_validate(u) for u in items],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, session: SessionDep, actor: ActorDep) -> User:
    user = User(id=uuid.uuid4(), **body.model_dump())
    session.add(user)
    audit(
        session,
        action="user.created",
        entity_type="user",
        entity_id=user.id,
        actor_id=actor_id(actor),
        role=body.role,
    )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(user)
    return user


@router.get("/{user_id}", response_model=UserRead)
async def get_user(user_id: uuid.UUID, session: SessionDep) -> User:
    return await get_or_404(session, User, user_id)


@router.patch("/{user_id}", response_model=UserRead)
async def update_user(
    user_id: uuid.UUID, body: UserUpdate, session: SessionDep, actor: ActorDep
) -> User:
    user = await get_or_404(session, User, user_id)
    changed: dict[str, Any] = {}
    for field, value in body.changes().items():
        old = getattr(user, field)
        if old != value:
            changed[field] = (old, value)
            setattr(user, field, value)
    if changed:
        audit(
            session,
            action="user.updated",
            entity_type="user",
            entity_id=user.id,
            actor_id=actor_id(actor),
            **changed,
        )
    await commit(session, conflict=CONFLICT, in_use=IN_USE)
    await session.refresh(user)
    return user
