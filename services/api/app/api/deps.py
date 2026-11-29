"""Shared FastAPI dependencies and persistence helpers for route modules."""

from dataclasses import dataclass
from typing import Annotated, Any, NoReturn

from fastapi import Depends, HTTPException, Query, status
from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.db.session import get_session

SessionDep = Annotated[AsyncSession, Depends(get_session)]

# PostgreSQL SQLSTATE codes
_UNIQUE_VIOLATION = "23505"
_FOREIGN_KEY_VIOLATION = "23503"
_CHECK_VIOLATION = "23514"


@dataclass(frozen=True)
class Pagination:
    limit: int
    offset: int


def pagination(
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Pagination:
    return Pagination(limit=limit, offset=offset)


PaginationDep = Annotated[Pagination, Depends(pagination)]


async def paginate[M: Base](
    session: AsyncSession, stmt: Select[M], page: Pagination
) -> tuple[list[M], int]:
    total = await session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    rows = await session.scalars(stmt.limit(page.limit).offset(page.offset))
    return list(rows), total or 0


async def get_or_404[M: Base](session: AsyncSession, model: type[M], obj_id: Any) -> M:
    obj = await session.get(model, obj_id)
    if obj is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} not found")
    return obj


def _sqlstate(exc: IntegrityError) -> str | None:
    orig = exc.orig
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return str(code) if code else None


def raise_integrity_error(exc: IntegrityError, *, conflict: str, in_use: str) -> NoReturn:
    """Translate a database constraint violation into a client error."""
    code = _sqlstate(exc)
    if code == _UNIQUE_VIOLATION:
        raise HTTPException(status.HTTP_409_CONFLICT, conflict) from exc
    if code == _FOREIGN_KEY_VIOLATION:
        raise HTTPException(status.HTTP_409_CONFLICT, in_use) from exc
    if code == _CHECK_VIOLATION:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "value violates a data constraint"
        ) from exc
    raise exc


async def commit(session: AsyncSession, *, conflict: str, in_use: str) -> None:
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise_integrity_error(exc, conflict=conflict, in_use=in_use)
