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
| `GET/POST /notifications/devices`, `POST /notifications/devices/unregister` | The caller's push devices (M13): register an Expo push token (`ios`/`android`), list them with masked tokens, or remove one. Push is sent only when `NOTIFICATION_CHANNELS` includes `push` — see [docs/MOBILE.md](../../docs/MOBILE.md) |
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

## Analytics API (milestone 9)

Definitions, formulas and limitations: [docs/ANALYTICS.md](../../docs/ANALYTICS.md).

All endpoints are under `/api/v1/analytics` and read only `machine_rollups` (15-minute buckets
kept current by the rollup job every `ANALYTICS_INTERVAL_S`).

**Shared filters:**
- `start`/`end`: default the last 7 days; at most 366 days.
- `site_id`, `machine_type` and `machine_id`: each repeatable.
- `granularity`: `auto`, `hour` (ranges ≤ 31 days), `day`, `week` or `month`.
- `include_archived`

Machines outside your sites are never included. A site or machine you can't reach returns 404,
and an invalid range returns 422.

| Method & path | Purpose |
|---|---|
| `GET /analytics/status` | Rollup freshness: `data_through`, `last_run_at`, `machines_with_data` |
| `GET /analytics/machines` | Machines in the filter (for pickers), with site and type |
| `GET /analytics/energy` · `/energy.csv` | kWh per period, site and machine; average and peak power, coverage, share, kWh per running hour, load profile, peak hours, `data_source`, assumptions |
| `GET /analytics/operations` · `/operations.csv` | Uptime, downtime, availability, utilisation, load, time outside limits, health and degradation trend, failures, MTBF/MTTR (null with a note when history is short), work orders; machine table paged by `limit` (1–500) and `offset` |
| `GET /analytics/insights` | The range against the previous `baseline_days` (7–90, default 14): flagged conditions with explanation, evidence, confidence and any open alert already covering them; `checked` and `skipped` with reasons |
| `GET /analytics/recommendations` · `/recommendations.csv` | Paged; filter `status` (repeatable), `site_id`, `machine_id`, `kind`; ordered by priority |
| `POST /analytics/recommendations/generate` | Analyse the last 7 days now (`site_id` optional); needs `recommendations.manage` on every site involved |
| `GET /analytics/recommendations/{id}` | One recommendation with evidence, linked incident and work order |
| `POST /analytics/recommendations/{id}/status` | `{status, note?, create_work_order?}`. Transitions: new → accepted / rejected; accepted → completed / rejected; any other is 409. Needs `recommendations.manage` (and `work_orders.manage` to create a work order) |
| `POST /analytics/optimization` | `{site_id?, machine_ids?, weights, start?, end?}`: baseline vs optimised (simulated) for ≤ 12 machines with the milestone-6 optimiser, beside measured power; needs `simulations.run`. Nothing is sent to any machine |
| `GET /analytics/report` · `/report.csv` | Energy, operations, insights and open recommendations in one payload, for the printable report; long-format CSV |

## Copilot API (milestone 10)

Design, configuration, security and limitations: [docs/COPILOT.md](../../docs/COPILOT.md).

All endpoints are under `/api/v1/copilot` and need a session. Conversations belong to their
owner; anyone else gets 404. Tools call the other `/api/v1` routes as the caller, so every
answer is limited to the caller's role and sites.

| Method & path | Purpose |
|---|---|
| `GET /copilot/status` | Whether a model is configured, provider, models, server-side fallback, limits |
| `GET /copilot/conversations` | Your conversations, newest first |
| `POST /copilot/conversations` | `{title?, context?}` → a new conversation |
| `GET /copilot/conversations/{id}` | Messages with sources, tool calls and charts; answers that drew on a site you can no longer reach are withheld |
| `PATCH /copilot/conversations/{id}` | `{title}` |
| `DELETE /copilot/conversations/{id}` | Delete it and its messages |
| `POST /copilot/conversations/{id}/messages` | `{content, context?}` → the question and the answer (`mode`: `model`, `grounded` or `error`). 429 with `Retry-After` over the per-minute limit |
| `POST /copilot/conversations/{id}/retry` | Answer the last question again |
| `POST /copilot/machines/{id}/diagnosis` | Facts, predictions and unavailable evidence kept apart, freshness, evidence coverage, and the model's interpretation when configured |
| `GET /copilot/maintenance` | `site_id?` / `machine_id?`: predictive recommendations without a work order (with evidence), open analytics recommendations and open work orders |
| `POST /copilot/maintenance/draft` | Validate a work-order draft; creates nothing. The web app creates the order with `POST /work-orders` after the user confirms |
| `GET /copilot/usage` | `days` (1–90), `scope=me` or `organization` (needs `org.manage`): requests, tokens, estimated cost, latency, errors by kind and mode |

`context` (all optional, unknown keys refused): `page`, `site_id`, `machine_id`,
`incident_id`, `alert_id`, `work_order_id`.

**Evaluation:** the 17 cases in `evals/copilot_cases.json` run in grounded mode with the test
suite. To run them against the configured model (this makes paid API calls):

```bash
COPILOT_LIVE_EVAL=1 ANTHROPIC_API_KEY=... TEST_DATABASE_URL=... pytest tests/test_copilot.py -k live
```


## Integrations API (milestone 11)

Design, setup, signature verification and limitations: [docs/INTEGRATIONS.md](../../docs/INTEGRATIONS.md).

**Management** (`/api/v1/integrations`, session): `integrations.manage` for changes, API keys
and webhooks; `integrations.view` (site managers) for reading status on their sites.

| Method & path | Purpose |
|---|---|
| `GET /integrations/catalog` | Kinds with their configuration schema, API scopes, webhook events, whether webhooks are available |
| `GET /integrations/health` | Status, last sync, errors and volume for every visible integration; webhook and API-key totals for admins |
| `GET /integrations/metrics` | Prometheus text (admins) |
| `GET` · `POST /integrations` | List; create `{kind, name, site_id, config, secret_env?, enabled?}` |
| `GET` · `PATCH` · `DELETE /integrations/{id}` | Read, change, delete |
| `POST /integrations/{id}/test` | Probe the connection now (`simulated: true` when nothing external was contacted) |
| `POST /integrations/{id}/retry` | Reconnect now, skipping the back-off |
| `GET /integrations/{id}/events` | Recent events (connects, errors, tests) |
| `GET` · `POST /integrations/api-keys` | List; create (the full key is in this response only) |
| `POST /integrations/api-keys/{id}/revoke` · `GET …/requests` | Revoke; request log |
| `GET` · `POST /integrations/webhooks` | List; create (the signing secret is in this response only) |
| `PATCH` · `DELETE /integrations/webhooks/{id}` | Change; delete |
| `POST /integrations/webhooks/{id}/rotate-secret` · `/test` · `/retry?delivery_id=` | New secret; queue a test event; re-queue failed deliveries |
| `GET /integrations/webhooks/{id}/deliveries` | Delivery log |
| `GET /integrations/import/{machines\|sensors}/template` | CSV template |
| `POST /integrations/import/{kind}/preview` · `/commit` | `{csv}` → row-level plan; commit creates new rows only, refused (422 with the plan) while any row has an error |
| `GET /integrations/export/{dataset}` | `machines`, `sensors`, `alerts`, `incidents`, `work_orders`, `environment`; `site_id?`, `since?`, `until?` |

**Public API** (`/api/v1/public`, `X-API-Key: itw_…` or `Authorization: Bearer itw_…`):
`/me`, `/sites`, `/machines`, `/machines/{id}`, `/machines/{id}/readings`, `POST /telemetry`,
`/alerts`, `/incidents`, `/work-orders`, `/environment`. Scopes and limits are listed in
[docs/INTEGRATIONS.md](../../docs/INTEGRATIONS.md#5-public-api).

**Tests:** external systems are simulated (in-process MQTT broker and OPC UA server, mocked HTTP
transports). Those tests carry the `simulated_external` marker: run them alone with
`pytest -m simulated_external`, or skip them with `-m "not simulated_external"`.

## Production readiness (milestone 12)

| Path / module | Purpose |
|---|---|
| `GET /healthz` | Liveness |
| `GET /readyz` | Readiness: database, migration head, workers started (200 or 503 with a report) |
| `GET /metrics` | Prometheus metrics; bearer `METRICS_TOKEN`, 404 outside development without one |
| `app/core/observability.py` | Request/correlation IDs, security headers, body limit, access log, metrics |
| `app/core/logging.py` | Text/JSON logging with secret redaction |
| `app/core/workers.py` | Supervisor that restarts background loops with backoff |
| `app/core/readiness.py` | `/readyz` checks |

New settings: `LOG_FORMAT`, `METRICS_ENABLED`, `METRICS_TOKEN`, `MAX_REQUEST_BYTES`,
`DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_S`, `DB_STATEMENT_TIMEOUT_MS`,
`CONNECTOR_ALLOW_PRIVATE_TARGETS`, `INTEGRATIONS_CA_DIR` and `LOGIN_MAX_FAILURES_PER_IP`.
In staging and production, the API refuses to start with unsafe settings. Tests are in
`tests/test_production_readiness.py`. See [docs/OPERATIONS.md](../../docs/OPERATIONS.md) and
[docs/SECURITY.md](../../docs/SECURITY.md).
