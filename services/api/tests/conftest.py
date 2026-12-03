"""Test configuration.

Database tests run against a real PostgreSQL (optionally with TimescaleDB) named by
TEST_DATABASE_URL, e.g.

    TEST_DATABASE_URL=postgresql+asyncpg://user@localhost:5432/industrialtwin_test

Without it they are skipped. The database is wiped: never point this at real data.
"""

import os
import uuid
from collections.abc import AsyncIterator, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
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
os.environ["ANALYTICS_ENABLED"] = "false"  # tests run rollups/recommendations explicitly
# Milestone 11: a test-only key for webhook signing secrets. Tests send webhooks through mock
# transports, so targets are not resolved unless a test turns the private-address check on.
os.environ["INTEGRATIONS_SECRET_KEY"] = "test-only-integrations-key-" + "0" * 32
os.environ["WEBHOOK_ALLOW_PRIVATE_TARGETS"] = "true"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from app.auth.service import platform_organization  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.security import hash_password, new_token, token_hash  # noqa: E402
from app.db.session import dispose_engine, get_engine, get_sessionmaker  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuthSession, Organization, SiteMembership, User  # noqa: E402
from app.models.operations import UserRole  # noqa: E402
from app.telemetry.runtime import TelemetryRuntime  # noqa: E402

API_DIR = Path(__file__).resolve().parent.parent
TABLES = (
    "push_devices, api_requests, api_keys, webhook_deliveries, webhook_endpoints, "
    "environment_readings, "
    "integration_events, integrations, "
    "copilot_usage, copilot_messages, copilot_conversations, "
    "analytics_recommendations, machine_rollups, analytics_jobs, "
    "invitations, auth_sessions, site_memberships, audit_log, notifications, work_order_events, "
    "work_orders, incident_events, alerts, "
    "incidents, users, simulation_runs, machine_anomalies, drift_events, machine_predictions, "
    "machine_states, "
    "machine_readings, sensor_readings, sensors, assets, sites, organizations"
)
# One real scrypt hash for every test user (hashing is deliberately slow).
TEST_PASSWORD = "correct horse battery staple"  # noqa: S105 (test-only)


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


@cache
def _password_hash() -> str:
    return hash_password(TEST_PASSWORD)


@dataclass
class SignedIn:
    id: str
    email: str
    token: str
    organization_id: str


async def add_user(
    role: UserRole | str = UserRole.ORG_ADMIN,
    *,
    sites: Iterable[str] = (),
    org: str | None = None,
    email: str | None = None,
    name: str | None = None,
    active: bool = True,
) -> SignedIn:
    """Create a signed-in user directly in the database (organization created if needed).

    ``org=None`` is the platform organization; ``sites`` are site ids to be a member of."""
    role = UserRole(role)
    async with get_sessionmaker()() as session:
        if org is None:
            organization = await platform_organization(session)
        else:
            found = await session.scalar(select(Organization).where(Organization.slug == org))
            organization = found or Organization(slug=org, name=org.title())
            session.add(organization)
            await session.flush()
        email = email or f"{role.value}.{uuid.uuid4().hex[:8]}@example.test"
        user = User(
            organization_id=organization.id,
            email=email,
            name=name or role.value.replace("_", " ").title(),
            role=role,
            active=active,
            password_hash=_password_hash(),
        )
        session.add(user)
        await session.flush()
        for sid in sites:
            session.add(SiteMembership(user_id=user.id, site_id=uuid.UUID(str(sid))))
        token = new_token()
        session.add(
            AuthSession(
                user_id=user.id,
                token_hash=token_hash(token),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        await session.commit()
        return SignedIn(str(user.id), email, token, str(organization.id))


def authed(user: SignedIn) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": f"Bearer {user.token}"},
    )


@pytest.fixture
async def db_client(migrated_db: None) -> AsyncIterator[AsyncClient]:
    """HTTP client backed by a migrated, empty test database, signed in as an organization
    admin of the platform organization (``db_client.user`` describes that user)."""
    admin = await add_user(UserRole.ORG_ADMIN, email="admin@example.test", name="Test Admin")
    async with authed(admin) as c:
        c.user = admin  # type: ignore[attr-defined]
        yield c
    async with get_engine().begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    # Engines are bound to the test's event loop; drop it so the next test gets a fresh one.
    await dispose_engine()


@pytest.fixture
async def as_user(db_client: AsyncClient) -> AsyncIterator[Any]:
    """Factory for clients signed in as other users: ``await as_user("viewer", sites=[id])``.
    Returns ``(client, SignedIn)``."""
    clients: list[AsyncClient] = []

    async def make(role: UserRole | str, **kwargs: Any) -> tuple[AsyncClient, SignedIn]:
        user = await add_user(role, **kwargs)
        c = authed(user)
        clients.append(c)
        return c, user

    yield make
    for c in clients:
        await c.aclose()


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
