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
  models/            # sites/assets/sensors, telemetry, predictions, anomalies, operations (M7)
  schemas/           # Pydantic request/response models
  api/deps.py        # session, pagination, 404/409 helpers
  api/actor.py       # X-Acting-User (asserted, not authenticated)
  api/v1/routes/     # one module per resource
  operations/        # M7: alert rules + engine, incidents, lifecycles, recommendations,
                     #     notifications (channel interface), audit log
  scripts/seed.py    # sample data loader
migrations/          # Alembic (async)
tests/
```

## Operations API (milestone 7)

All under `/api/v1`. Lists return `{items, total, limit, offset}` (`limit` ≤ 100). Writes
accept an optional `X-Acting-User: <user id>` header that attributes the change (audit log,
timelines); it is **asserted by the client, not authenticated**, and an unknown or inactive
id is rejected with 422. Invalid lifecycle transitions return 409 with the allowed targets;
validation errors return 422.

| Method & path | Purpose |
|---|---|
| `GET/POST /users`, `GET/PATCH /users/{id}` | People who can be assigned work (deactivate with `active: false`; never deleted) |
| `GET /alerts` | Filter `status` (repeatable), `severity` (repeatable), `rule`, `machine_id`, `active`, `q`; sort `last_seen_at`/`first_seen_at`/`severity` |
| `GET /alerts/{id}` | One alert, with `source_link` to the anomaly/prediction/state that raised it and `simulated` |
| `POST /alerts/evaluate` | Run the alert engine now (it also runs every `ALERT_INTERVAL_S`) |
| `POST /alerts/{id}/acknowledge` · `/resolve` | Acknowledge an active alert; resolve by hand |
| `POST /alerts/{id}/incident` | Open an incident for the alert, or link it to an open one (`incident_id`) |
| `GET/POST /incidents`, `GET/PATCH /incidents/{id}` | Filter `status`, `severity`, `open`, `machine_id`, `assignee_id`, `unassigned`, `q` (title, machine, `INC-12`) |
| `POST /incidents/{id}/status` | open → acknowledged → investigating → resolved (needs `resolution`) → closed; resolved → investigating reopens |
| `POST /incidents/{id}/assign` · `/notes` · `/alerts/{alert_id}` | Assign (or `null` to unassign), add a note, link an alert |
| `GET /maintenance/recommendations` | What the models recommend now, minus anything with an open work order (`machine_id` optional) |
| `GET/POST /work-orders`, `GET/PATCH /work-orders/{id}` | Filter `status`, `priority`, `open`, `overdue`, `machine_id`, `assignee_id`, `q` (`WO-12`); sort `due_at`/`priority`/`created_at`/`number`. A second open order for the same `recommendation_key` is 409 |
| `POST /work-orders/{id}/status` | pending ⇄ scheduled (needs `scheduled_for`) → in_progress → completed (needs `completion_notes`); cancel from any open state |
| `POST /work-orders/{id}/assign` · `/notes` | Assign a technician, add a note |
| `GET /notifications` · `/unread-count`, `POST /notifications/{id}/read` · `/read-all` | The acting user's in-app notifications (400 without `X-Acting-User`, 403 for someone else's) |
| `GET /operations/summary` | Active alerts by severity, open incidents, unresolved critical, open/overdue work orders, engine last run |
| `GET /operations/machines` | Machine-wise alert, incident and maintenance history (search, sort, paging) |
| `GET /operations/machines/{id}/timeline` | Alerts raised/resolved, incidents and work orders with their status changes, newest first |
| `GET /audit` | Audit log; filter `entity_type`, `entity_id`, `actor_id`, `action` |

The live WebSocket (`/ws/live`) also carries `{"type": "alerts", "created", "resolved"}` after
an engine run that changed something and `{"type": "notifications", "recipients": [...]}` when
someone's inbox changed.
