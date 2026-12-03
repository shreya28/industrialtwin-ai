"""Health endpoints that report real dependency state (no hardcoded 'ok')."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from redis.asyncio import Redis
from sqlalchemy import text

from app import __version__
from app.core.config import Settings, get_settings
from app.db.session import get_engine
from app.schemas.health import DependencyStatus, HealthResponse
from app.telemetry.runtime import TelemetryRuntime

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


_redis_clients: dict[str, Redis] = {}


def _make_redis_check(url: str) -> Callable[[], Awaitable[None]]:
    async def check() -> None:
        # One pooled client per URL rather than a new connection per health call.
        client = _redis_clients.get(url)
        if client is None:
            client = _redis_clients[url] = Redis.from_url(url)
        await client.ping()

    return check


def _mqtt_status(request: Request) -> DependencyStatus:
    """MQTT is a long-lived connection, so report its live state instead of probing."""
    runtime: TelemetryRuntime = request.app.state.telemetry
    if runtime.mqtt is None:
        return DependencyStatus(name="mqtt", status="disabled", detail="MQTT_ENABLED=false")
    if runtime.mqtt.connected:
        return DependencyStatus(name="mqtt", status="ok")
    return DependencyStatus(name="mqtt", status="unavailable", detail="not connected to broker")


@router.get("/health", response_model=HealthResponse)
async def health(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> HealthResponse:
    timeout = settings.dependency_timeout_seconds
    probed = await asyncio.gather(
        _probe("postgres", _check_postgres, timeout),
        _probe("redis", _make_redis_check(str(settings.redis_url)), timeout),
    )
    deps = [*probed, _mqtt_status(request)]
    overall = "degraded" if any(d.status == "unavailable" for d in deps) else "ok"
    return HealthResponse(
        status=overall,
        service=settings.app_name,
        version=__version__,
        environment=settings.environment,
        dependencies=deps,
    )
