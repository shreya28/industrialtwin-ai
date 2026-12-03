"""Milestone 12: production hardening — request IDs, security headers, body limits, metrics,
readiness, error handling, log redaction, configuration guard, worker supervision, and the
security fixes from the M12 audit (tenant-bound secrets, connector SSRF guard, webhook DNS
pinning, atomic API key rate limits, scoped recommendation keys, sign-in throttling)."""

import asyncio
import json
import logging
import uuid
from typing import Any

import httpx
import pytest
from fastapi import APIRouter
from httpx import ASGITransport, AsyncClient

from app.auth.service import login_throttle
from app.core import workers
from app.core.config import Settings, get_settings
from app.core.logging import ContextFilter, JsonFormatter, scrub
from app.integrations import webhooks
from app.main import app
from tests.conftest import TEST_PASSWORD, add_user, create, make_asset, make_site

API = "/api/v1"


# --- request context, headers, limits -------------------------------------------------------


async def test_request_ids_are_generated_echoed_and_sanitised(client: AsyncClient) -> None:
    resp = await client.get("/healthz")
    generated = resp.headers["x-request-id"]
    assert len(generated) == 32 and resp.headers["x-correlation-id"] == generated
    resp = await client.get(
        "/healthz", headers={"X-Request-ID": "abc-123", "X-Correlation-ID": "flow.7"}
    )
    assert resp.headers["x-request-id"] == "abc-123"
    assert resp.headers["x-correlation-id"] == "flow.7"
    # Anything that could forge log lines is replaced, not echoed.
    resp = await client.get("/healthz", headers={"X-Request-ID": "bad id\twith tab"})
    assert resp.headers["x-request-id"] != "bad id\twith tab"


async def test_security_headers_are_set(client: AsyncClient) -> None:
    resp = await client.get("/healthz")
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"
    assert resp.headers["referrer-policy"] == "no-referrer"
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    # HSTS only over HTTPS (and only in staging/production).
    assert "strict-transport-security" not in resp.headers


async def test_cors_allows_only_listed_origins_and_headers(client: AsyncClient) -> None:
    preflight = {
        "Origin": "http://localhost:3000",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }
    ok = await client.options(f"{API}/health", headers=preflight)
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    evil = await client.options(
        f"{API}/health", headers={**preflight, "Origin": "https://evil.test"}
    )
    assert "access-control-allow-origin" not in evil.headers


async def test_oversized_bodies_are_rejected_before_reading(client: AsyncClient) -> None:
    limit = get_settings().max_request_bytes
    resp = await client.post(
        f"{API}/auth/login",
        content=b"{" + b" " * limit + b"}",
        headers={"content-type": "application/json"},
    )
    assert resp.status_code == 413 and resp.json() == {"detail": "Request body too large"}
    assert resp.headers["x-request-id"]

    # A chunked body without Content-Length is counted while it streams.
    async def chunks() -> Any:
        for _ in range(limit // 65_536 + 2):
            yield b" " * 65_536

    resp = await client.post(
        f"{API}/auth/login", content=chunks(), headers={"content-type": "application/json"}
    )
    assert resp.status_code == 413


async def test_unhandled_errors_return_json_without_internals(
    caplog: pytest.LogCaptureFixture,
) -> None:
    router = APIRouter()

    @router.get("/__boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    app.include_router(router)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
        ) as c:
            resp = await c.get("/__boom", headers={"X-Request-ID": "req-500"})
    finally:
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", "") != "/__boom"]
    assert resp.status_code == 500
    assert resp.json() == {"detail": "Internal server error", "request_id": "req-500"}
    assert "secret internal detail" not in resp.text


# --- metrics and readiness ------------------------------------------------------------------


async def test_metrics_expose_http_worker_and_runtime_series(client: AsyncClient) -> None:
    await client.get("/healthz")
    body = (await client.get("/metrics")).text
    assert 'itw_http_requests_total{method="GET",route="/healthz",status="200"}' in body
    assert "itw_http_request_duration_seconds_bucket" in body
    assert "itw_websocket_connections" in body
    assert "itw_ingest_queue_depth" in body
    assert "itw_ml_inference_seconds" in body and "itw_llm_requests_total" in body


async def test_metrics_need_the_token_and_are_off_in_production_without_one(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pydantic import SecretStr

    settings = get_settings()
    monkeypatch.setattr(settings, "metrics_token", SecretStr("t" * 32))
    assert (await client.get("/metrics")).status_code == 401
    ok = await client.get("/metrics", headers={"Authorization": "Bearer " + "t" * 32})
    assert ok.status_code == 200
    # create_app captured the settings object, so patching it reaches the endpoint.
    monkeypatch.setattr(settings, "metrics_token", None)
    monkeypatch.setattr(settings, "environment", "production")
    assert (await client.get("/metrics")).status_code == 404


async def test_readiness_needs_database_at_head_and_started_workers(
    db_client: AsyncClient, fresh_runtime: Any
) -> None:
    resp = await db_client.get("/readyz")
    assert resp.status_code == 503  # the test runtime's workers were never started
    report = resp.json()
    assert report["checks"]["database"]["ok"] is True
    fresh_runtime.started = True
    resp = await db_client.get("/readyz")
    assert resp.status_code == 200 and resp.json()["status"] == "ready"


async def test_readiness_fails_without_a_database(
    client: AsyncClient, fresh_runtime: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.core import readiness

    unreachable = create_async_engine("postgresql+asyncpg://x:y@127.0.0.1:1/x")
    monkeypatch.setattr(readiness, "get_engine", lambda: unreachable)
    fresh_runtime.started = True
    resp = await client.get("/readyz")
    assert resp.status_code == 503
    assert resp.json()["checks"]["database"]["ok"] is False
    assert (await client.get("/healthz")).status_code == 200  # still alive


# --- logging --------------------------------------------------------------------------------


def _format(record: logging.LogRecord) -> dict[str, Any]:
    ContextFilter().filter(record)
    out: dict[str, Any] = json.loads(JsonFormatter().format(record))
    return out


def test_logs_are_json_with_ids_and_secrets_are_redacted() -> None:
    key = "itw_0123456789_" + "A" * 43  # gitleaks:allow - fake key for the redaction test
    record = logging.LogRecord(
        "t", logging.INFO, __file__, 1, "key %s from postgresql://u:pw@db/x", (key,), None
    )
    record.password = "hunter2hunter2"  # noqa: S105 - extra field with a secret-looking name
    record.api_key_id = "c0ffee"  # identifiers stay
    entry = _format(record)
    assert entry["request_id"] == "-" and entry["level"] == "INFO"
    assert "A" * 43 not in entry["message"] and "itw_0123456789_[redacted]" in entry["message"]
    assert ":pw@" not in entry["message"]
    assert entry["password"] == "[redacted]"  # noqa: S105
    assert entry["api_key_id"] == "c0ffee"
    assert scrub("Authorization: Bearer abcdefghijklmnop") == "Authorization: Bearer [redacted]"
    assert "sk-[redacted]" in scrub("key sk-ant-api03-abcdefghijklmnopqrstu")


# --- configuration guard --------------------------------------------------------------------


def _prod(**overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "environment": "production",
        "database_url": "postgresql+asyncpg://u:p@db:5432/x",
        "redis_url": "redis://redis:6379/0",
        "cors_origins": "https://twin.example.com",
        "web_base_url": "https://twin.example.com",
        "mqtt_enabled": True,
        "mqtt_username": "api",
        "webhook_allow_private_targets": False,  # conftest turns it on for the test run
    }
    return Settings(**{**base, **overrides})


def test_production_configuration_guard() -> None:
    assert _prod().production_problems() == ([], [])
    errors, _ = _prod(
        cors_origins="*",
        session_cookie_secure=False,
        webhook_allow_private_targets=True,
        integrations_secret_key="short",  # noqa: S106
    ).production_problems()
    assert len(errors) == 4
    _, warnings = _prod(
        cors_origins="http://twin.example.com", mqtt_username=None
    ).production_problems()
    assert len(warnings) == 2
    assert Settings(environment="development", cors_origins="*").production_problems() == ([], [])
    assert _prod().effective_log_format == "json"
    assert _prod().connector_private_targets_allowed is False


# --- worker supervision ---------------------------------------------------------------------


async def test_crashed_workers_are_restarted_and_reported() -> None:
    workers.reset()
    runs = 0
    beat_seen = asyncio.Event()

    async def flaky() -> None:
        nonlocal runs
        runs += 1
        if runs < 3:
            raise RuntimeError("boom")
        workers.beat("flaky")
        beat_seen.set()
        await asyncio.sleep(3600)

    task = asyncio.create_task(workers.supervise("flaky", flaky, min_backoff_s=0.01))
    try:
        async with asyncio.timeout(2):
            await beat_seen.wait()
        (status,) = workers.workers()
        assert status.state == "running" and status.restarts == 2
        assert status.last_error == "RuntimeError" and status.last_beat is not None
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert workers.workers()[0].state == "stopped"
    workers.reset()


def test_stale_workers_are_detected() -> None:
    status = workers.WorkerStatus("w", interval_s=10, started_at=0.0)
    assert status.stale(now=1_000.0)
    status.last_beat = 990.0
    assert not status.stale(now=1_000.0)


# --- audit fixes: tenant-bound secrets and connector targets ---------------------------------


MQTT = {
    "host": "broker.plant.example",
    "topics": ["plant/+/telemetry"],
    "machine_topic_level": 1,
    "metrics": {"temperature_c": "temp"},
    "username": "itw",
}


async def test_organizations_can_only_name_their_own_secret_variables(as_user: Any) -> None:
    other, _ = await as_user("org_admin", org="acme")
    site = await create(other, f"{API}/sites", code="ACM-01", name="Acme")
    body = {"kind": "mqtt", "name": "B", "site_id": site["id"], "config": MQTT}
    stolen = await other.post(
        f"{API}/integrations", json={**body, "secret_env": "ITW_SECRET_PLANT_BROKER"}
    )
    assert stolen.status_code == 422 and "ITW_SECRET_ACME_" in stolen.text
    own = await other.post(
        f"{API}/integrations", json={**body, "secret_env": "ITW_SECRET_ACME_BROKER"}
    )
    assert own.status_code == 201
    catalog = (await other.get(f"{API}/integrations/catalog")).json()
    assert catalog["secret_env_prefix"] == "ITW_SECRET_ACME_"  # noqa: S105


async def test_connectors_cannot_reach_private_addresses_outside_development(
    db_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "connector_allow_private_targets", False)
    site = await make_site(db_client, code="S-1", name="S")
    for host in ("127.0.0.1", "169.254.169.254", "10.0.0.5"):
        created = await create(
            db_client,
            f"{API}/integrations",
            kind="mqtt",
            name=f"x-{host}",
            site_id=site["id"],
            config={**MQTT, "host": host, "username": None},
        )
        result = (await db_client.post(f"{API}/integrations/{created['id']}/test")).json()
        assert result["ok"] is False, host
        assert "private or reserved" in json.dumps(result), result


async def test_tls_ca_file_must_live_in_the_configured_directory(
    db_client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    site = await make_site(db_client, code="S-1", name="S")
    body = {"kind": "mqtt", "name": "x", "site_id": site["id"]}
    cfg = {**MQTT, "username": None}
    resp = await db_client.post(
        f"{API}/integrations", json={**body, "config": {**cfg, "tls_ca_file": "/etc/passwd"}}
    )
    assert resp.status_code == 422 and "INTEGRATIONS_CA_DIR" in resp.text
    (tmp_path / "plant-ca.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    monkeypatch.setattr(get_settings(), "integrations_ca_dir", str(tmp_path))
    escape = await db_client.post(
        f"{API}/integrations", json={**body, "config": {**cfg, "tls_ca_file": "../../etc/passwd"}}
    )
    assert escape.status_code == 422
    ok = await db_client.post(
        f"{API}/integrations", json={**body, "config": {**cfg, "tls_ca_file": "plant-ca.pem"}}
    )
    assert ok.status_code == 201


async def test_webhooks_connect_to_the_vetted_address(monkeypatch: pytest.MonkeyPatch) -> None:
    """DNS rebinding: the request goes to the IP that passed the check, with the original
    name in the Host header and for TLS."""
    monkeypatch.setattr(get_settings(), "webhook_allow_private_targets", False)

    async def fake_getaddrinfo(host: str, port: int, **_: Any) -> list[Any]:
        assert host == "hooks.example.com"
        return [(0, 0, 0, "", ("93.184.216.34", port))]

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    endpoint = type(
        "E",
        (),
        {
            "id": uuid.uuid4(),
            "url": "https://hooks.example.com/itw",
            "secret_version": 1,
            "organization_id": uuid.uuid4(),
        },
    )()
    monkeypatch.setattr(webhooks, "envelope", lambda *_: b"{}")
    delivery = type("D", (), {"id": uuid.uuid4(), "event_type": "incident.created"})()
    result = await webhooks.post(
        endpoint,
        delivery,
        transport=httpx.MockTransport(handler),
    )
    assert result.ok
    (request,) = seen
    assert request.url.host == "93.184.216.34"
    assert request.headers["host"] == "hooks.example.com"
    assert request.extensions["sni_hostname"] == "hooks.example.com"


# --- audit fixes: rate limits, recommendation keys, sign-in throttle ---------------------------


async def test_concurrent_api_key_requests_cannot_exceed_the_limit(db_client: AsyncClient) -> None:
    created = await create(
        db_client,
        f"{API}/integrations/api-keys",
        name="ERP",
        scopes=["machines:read"],
        all_sites=True,
        rate_limit_per_minute=3,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"x-api-key": created["key"]},
    ) as k:
        responses = await asyncio.gather(*(k.get(f"{API}/public/me") for _ in range(8)))
    codes = sorted(r.status_code for r in responses)
    assert codes.count(200) == 3 and codes.count(429) == 5
    log = (await db_client.get(f"{API}/integrations/api-keys/{created['id']}/requests")).json()
    assert sorted(r["status_code"] for r in log) == [200] * 3 + [429] * 5


async def test_recommendation_keys_do_not_collide_across_organizations(
    db_client: AsyncClient, as_user: Any
) -> None:
    other, _ = await as_user("org_admin", org="acme")
    their_site = await create(other, f"{API}/sites", code="ACM-01", name="Acme")
    their_asset = await make_asset(other, their_site["id"], tag="PMP-9")
    site = await make_site(db_client, code="S-1", name="S")
    asset = await make_asset(db_client, site["id"], tag="PMP-1")
    body = {
        "title": "Check bearing",
        "issue": "Vibration",
        "recommended_action": "Inspect",
        "recommendation_key": "analytics:AR-1",
    }
    await create(other, f"{API}/work-orders", asset_id=their_asset["id"], **body)
    mine = await db_client.post(f"{API}/work-orders", json={"asset_id": asset["id"], **body})
    assert mine.status_code == 201
    again = await db_client.post(f"{API}/work-orders", json={"asset_id": asset["id"], **body})
    assert again.status_code == 409


async def test_password_spraying_from_one_address_is_throttled(db_client: AsyncClient) -> None:
    login_throttle.reset()
    limit = get_settings().login_max_failures_per_ip
    try:
        for i in range(limit):
            resp = await db_client.post(
                f"{API}/auth/login",
                json={"email": f"u{i}@example.test", "password": "wrong-pw-1234"},
            )
            assert resp.status_code == 401
        user = await add_user("viewer", email="real@example.test")
        blocked = await db_client.post(
            f"{API}/auth/login", json={"email": user.email, "password": TEST_PASSWORD}
        )
        assert blocked.status_code == 429
    finally:
        login_throttle.reset()
