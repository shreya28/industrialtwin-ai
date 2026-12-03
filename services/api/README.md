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
| `.venv/bin/python -m app.scripts.create_admin --email … --name …` | Create an organization admin (password from `ITW_ADMIN_PASSWORD` or a prompt; `--org slug --org-name …` for a new organization) |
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
  api/access.py      # M8: session → Access (role, sites); permission and site checks
  api/actor.py       # the signed-in user, for attribution
  auth/              # M8: roles → permissions table; sessions, passwords, invitations
  api/v1/routes/     # one module per resource
  operations/        # M7: alert rules + engine, incidents, lifecycles, recommendations,
                     #     notifications (channel interface), audit log
  scripts/seed.py    # sample data loader
migrations/          # Alembic (async)
tests/
```

## Operations API (milestone 7)

All under `/api/v1`. Lists return `{items, total, limit, offset}` (`limit` ≤ 100). Since
milestone 8 every route needs a session, and changes are attributed to the signed-in user
(see [Access control](#access-control-milestone-8)). Invalid lifecycle transitions return 409
with the allowed targets; validation errors return 422.

| Method & path | Purpose |
|---|---|
| `GET /users?assignable=true` | People who can be assigned work on your sites (see milestone 8 for managing people) |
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
| `GET /notifications` · `/unread-count`, `POST /notifications/{id}/read` · `/read-all` | The signed-in user's in-app notifications (someone else's is 404) |
| `GET /operations/summary` | Active alerts by severity, open incidents, unresolved critical, open/overdue work orders, engine last run |
| `GET /operations/machines` | Machine-wise alert, incident and maintenance history (search, sort, paging) |
| `GET /operations/machines/{id}/timeline` | Alerts raised/resolved, incidents and work orders with their status changes, newest first |
| `GET /audit` | Audit log (needs `audit.read`); filter `entity_type`, `entity_id`, `actor_id`, `action` (exact, or a prefix ending in `.`), `site_id`, `start`/`end`, `q` |

The live WebSocket (`/ws/live`) also carries `{"type": "alerts"}` after an engine run that
changed something, and `{"type": "notifications"}` to the people whose inbox changed.

## Access control (milestone 8)

Roles, permissions and status codes: [docs/ROLES_AND_PERMISSIONS.md](../../docs/ROLES_AND_PERMISSIONS.md).

- No session → 401; missing permission → 403; a record or site you can't reach → 404; a change
  on an archived site → 409.
- Site-scoped lists (`/machines`, `/assets`, `/alerts`, `/incidents`, `/work-orders`,
  `/anomalies`, `/predictions/latest`, `/dashboard/overview`, `/operations/*`, …) accept
  `site_id` and return only your sites.
- Scripts send `Authorization: Bearer <token>`. Get one with `issue_token: true` on login or on
  accepting an invitation. Browsers use the `itw_session` cookie.

| Method & path | Purpose |
|---|---|
| `POST /auth/login` | `{email, password, issue_token?}` → profile, sets the session cookie; 401 on bad credentials, 429 when throttled |
| `POST /auth/logout` | Ends this session |
| `GET /auth/me` | You, your organization, role, permissions and reachable sites |
| `GET /auth/roles` | The role → permission table |
| `POST /auth/password` | Change your password (ends your other sessions) |
| `GET /auth/invitations/{token}` | Preview a pending invitation (no session needed) |
| `POST /auth/invitations/accept` | `{token, password, name?, issue_token?}` → activates the account and signs in |
| `GET/PATCH /organization` | Your organization; rename needs `org.manage` |
| `GET/POST /sites`, `GET/PATCH/DELETE /sites/{id}` | Sites you can reach; create and delete need `org.manage`, edit needs `site.edit`; delete only without machines |
| `POST /sites/{id}/archive` · `/restore` | Archive (read-only, kept) or restore |
| `GET /users`, `GET /users/{id}` | People who share a site with you; filter `status`, `role`, `site_id`, `assignable`, `q` |
| `POST /users/invitations` | `{name, email, role, site_ids}` → the person (status `invited`) and a one-time `invitation_url` |
| `POST /users/{id}/invitation` · `DELETE …` | Reissue (revokes the previous link) or revoke a pending invitation |
| `PATCH /users/{id}` | `name`, `role`, `site_ids`, `active` (deactivating ends their sessions) |
| `GET /fleet/overview` | Per-site comparison and totals; `site_id` (repeatable), `machine_type`, `state`, `start`/`end` (≤ 31 days), `include_archived`; lists unavailable metrics |
