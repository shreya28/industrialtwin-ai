"""Health endpoint tests.

These run without PostgreSQL/Redis: the dependencies point at closed ports,
so the endpoint must report them as unavailable rather than failing.
"""

import os

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@127.0.0.1:1/test")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1/0")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("DEPENDENCY_TIMEOUT_SECONDS", "0.5")

from httpx import ASGITransport, AsyncClient

from app.main import app


async def test_liveness() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "alive"}


async def test_health_reports_unavailable_dependencies() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    states = {d["name"]: d["status"] for d in body["dependencies"]}
    assert states == {"postgres": "unavailable", "redis": "unavailable"}
