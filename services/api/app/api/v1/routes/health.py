"""Health endpoints that report real dependency state (no hardcoded 'ok')."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends
from redis.asyncio import Redis
from sqlalchemy import text

from app import __version__
from app.core.config import Settings, get_settings
from app.db.session import get_engine
from app.schemas.health import DependencyStatus, HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter()


async def _probe(
    name: str, check: Callable[[], Awaitable[None]], limit_s: float
) -> DependencyStatus:
    start = time.perf_counter()
    try:
        async with asyncio.timeout(limit_s):
            await check()
    except Exception as exc:  # report any failure as unavailable, never crash health
        logger.warning("Dependency %s unavailable: %s", name, type(exc).__name__)
        return DependencyStatus(name=name, status="unavailable", detail=type(exc).__name__)
    return DependencyStatus(
        name=name,
        status="ok",
        latency_ms=round((time.perf_counter() - start) * 1000, 2),
    )


async def _check_postgres() -> None:
    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))


def _make_redis_check(url: str) -> Callable[[], Awaitable[None]]:
    async def check() -> None:
        client = Redis.from_url(url)
        try:
            await client.ping()
        finally:
            await client.aclose()

    return check


@router.get("/health", response_model=HealthResponse)
async def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    timeout = settings.dependency_timeout_seconds
    deps = await asyncio.gather(
        _probe("postgres", _check_postgres, timeout),
        _probe("redis", _make_redis_check(str(settings.redis_url)), timeout),
    )
    overall = "ok" if all(d.status == "ok" for d in deps) else "degraded"
    return HealthResponse(
        status=overall,
        service=settings.app_name,
        version=__version__,
        environment=settings.environment,
        dependencies=list(deps),
    )
