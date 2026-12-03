"""Test configuration.

Database tests run against a real PostgreSQL (optionally with TimescaleDB) named by
TEST_DATABASE_URL, e.g.

    TEST_DATABASE_URL=postgresql+asyncpg://user@localhost:5432/industrialtwin_test

Without it they are skipped. The database is wiped: never point this at real data.
"""

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

# Must be set before the app (and its cached settings) is imported.
os.environ["DATABASE_URL"] = TEST_DATABASE_URL or "postgresql+asyncpg://test:test@127.0.0.1:1/test"
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:1/0")
os.environ["ENVIRONMENT"] = "test"
os.environ.setdefault("DEPENDENCY_TIMEOUT_SECONDS", "0.5")
# Tests drive the telemetry pipeline directly; MQTT tests start their own broker.
os.environ["MQTT_ENABLED"] = "false"
os.environ["PREDICTIONS_ENABLED"] = "false"  # tests run predictions explicitly
os.environ["ALERTS_ENABLED"] = "false"  # tests run the alert engine explicitly

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.db.session import dispose_engine, get_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.telemetry.runtime import TelemetryRuntime  # noqa: E402

API_DIR = Path(__file__).resolve().parent.parent
TABLES = (
    "audit_log, notifications, work_order_events, work_orders, incident_events, alerts, "
    "incidents, users, simulation_runs, machine_anomalies, drift_events, machine_predictions, "
    "machine_states, "
    "machine_readings, sensor_readings, sensors, assets, sites"
)


@pytest.fixture(scope="session")
def migrated_db() -> Iterator[None]:
    """Upgrade, downgrade and re-upgrade once per run, exercising both migration directions."""
    if not TEST_DATABASE_URL:
        if os.environ.get("REQUIRE_DB_TESTS") == "1":  # CI: never skip silently
            pytest.fail("REQUIRE_DB_TESTS=1 but TEST_DATABASE_URL is not set")
        pytest.skip("TEST_DATABASE_URL not set; skipping database tests")
    cfg = Config(str(API_DIR / "alembic.ini"))
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield


@pytest.fixture(autouse=True)
def fresh_runtime() -> Iterator[TelemetryRuntime]:
    """Each test gets its own telemetry runtime (in-memory states, counters, hub)."""
    runtime = TelemetryRuntime(get_settings())
    app.state.telemetry = runtime
    yield runtime


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """HTTP client for endpoints that don't need the database."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await dispose_engine()


@pytest.fixture
async def db_client(migrated_db: None) -> AsyncIterator[AsyncClient]:
    """HTTP client backed by a migrated, empty test database."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    async with get_engine().begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    # Engines are bound to the test's event loop; drop it so the next test gets a fresh one.
    await dispose_engine()


# --- factories -----------------------------------------------------------------------------


async def create(c: AsyncClient, path: str, **body: Any) -> dict[str, Any]:
    resp = await c.post(path, json=body)
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()
    return data


async def make_site(c: AsyncClient, **overrides: Any) -> dict[str, Any]:
    return await create(c, "/api/v1/sites", **{"code": "CHN-01", "name": "Plant", **overrides})


async def make_asset(c: AsyncClient, site_id: str, **overrides: Any) -> dict[str, Any]:
    body = {"site_id": site_id, "tag": "PMP-01", "name": "Pump", "asset_type": "pump"}
    return await create(c, "/api/v1/assets", **{**body, **overrides})


async def make_sensor(c: AsyncClient, asset_id: str, **overrides: Any) -> dict[str, Any]:
    body = {
        "asset_id": asset_id,
        "tag": "VIB-DE",
        "name": "Vibration DE",
        "sensor_type": "vibration",
        "unit": "mm/s",
        "sampling_rate_hz": 10,
    }
    return await create(c, "/api/v1/sensors", **{**body, **overrides})


@pytest.fixture(scope="session")
def model_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small bundle actually trained in the test session (Random Forest on synthetic
    histories, including the milestone-5 anomaly layer). Shared by the API test modules."""
    from industrialtwin_ml.synthetic import make_history
    from industrialtwin_ml.train import save, train

    histories = [
        make_history("PMP-1", "pump", 1),
        make_history("FAN-1", "fan", 2),
        make_history("GBX-1", "gearbox", 3),
    ]
    out = tmp_path_factory.mktemp("models")
    save(train(histories, algorithms=("random_forest",), stride=15), out)
    return out
