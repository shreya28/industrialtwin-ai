"""Health endpoint tests. Dependency probes are stubbed, so no services are needed."""

import pytest
from httpx import AsyncClient

from app.api.v1.routes import health


async def _ok() -> None:
    return None


async def _down() -> None:
    raise ConnectionRefusedError


async def test_liveness(client: AsyncClient) -> None:
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "alive"}


async def test_health_ok_when_all_dependencies_respond(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health, "_check_postgres", _ok)
    monkeypatch.setattr(health, "_make_redis_check", lambda _url: _ok)
    body = (await client.get("/api/v1/health")).json()
    assert body["status"] == "ok"  # "disabled" does not degrade health
    deps = {d["name"]: d for d in body["dependencies"]}
    assert all(
        deps[n]["status"] == "ok" and deps[n]["latency_ms"] is not None
        for n in ("postgres", "redis")
    )
    assert deps["mqtt"]["status"] == "disabled"


async def test_health_degraded_reports_failing_dependency(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health, "_check_postgres", _down)
    monkeypatch.setattr(health, "_make_redis_check", lambda _url: _ok)
    resp = await client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "degraded"
    states = {d["name"]: (d["status"], d["detail"]) for d in body["dependencies"]}
    assert states == {
        "postgres": ("unavailable", "ConnectionRefusedError"),
        "redis": ("ok", None),
        "mqtt": ("disabled", "MQTT_ENABLED=false"),
    }
