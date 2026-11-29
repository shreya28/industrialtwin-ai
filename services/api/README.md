# IndustrialTwin AI — API service

FastAPI service exposing the platform's REST API. See the root `README.md` for full setup.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env          # then edit values
.venv/bin/uvicorn app.main:app --reload --port 8000
```

| Command | Purpose |
|---|---|
| `.venv/bin/alembic upgrade head` | Apply migrations |
| `.venv/bin/alembic check` | Fail if models and migrations have drifted |
| `.venv/bin/python -m app.scripts.seed` | Load **sample** config data (demo site, pump, motor, 7 sensors); idempotent |
| `.venv/bin/python -m app.scripts.register_fleet ../simulator/fleet.json` | Register the simulated fleet (site, 10 machines, limit sensors); idempotent |
| `TEST_DATABASE_URL=... .venv/bin/pytest` | Full test suite (see below) |
| `.venv/bin/ruff check . && .venv/bin/ruff format --check .` | Lint + format |
| `.venv/bin/mypy app tests` | Strict type check |

### Tests

Database tests need a real, **disposable** PostgreSQL database — it is migrated up, down and up
again, and truncated after every test:

```bash
createdb industrialtwin_test
TEST_DATABASE_URL=postgresql+asyncpg://$USER@localhost:5432/industrialtwin_test .venv/bin/pytest
```

Without `TEST_DATABASE_URL` only the database-free tests run and the rest are skipped. CI sets
`REQUIRE_DB_TESTS=1`, which turns that skip into a failure. The hypertable test is skipped unless
the database has TimescaleDB (CI uses the TimescaleDB image, so it runs there).

### TimescaleDB

Migration `0001` turns `sensor_readings` into a hypertable (1-day chunks, compression after
7 days) **only if the `timescaledb` extension is available**. On plain PostgreSQL — e.g.
Postgres.app — it stays an ordinary table with the same schema and API behaviour.

Layout:

```
app/
  main.py            # app factory, CORS, router mounting
  core/              # settings (env-driven), logging
  db/                # declarative Base, async engine/session
  models/            # Site, Asset, Sensor, SensorReading
  schemas/           # Pydantic request/response models
  api/deps.py        # session, pagination, 404/409 helpers
  api/v1/routes/     # health, sites, assets, sensors
  scripts/seed.py    # sample data loader
migrations/          # Alembic (async)
tests/
```
