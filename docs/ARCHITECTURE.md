# IndustrialTwin AI — Architecture

> Status legend: **Built** = exists and runs today · **Planned** = designed, not yet implemented.

## 1. Purpose

IndustrialTwin AI is a self-learning digital twin for industrial rotating equipment. It ingests
sensor telemetry, mirrors each asset's state in a live 3D model, detects anomalies, predicts
remaining useful life (RUL), explains its predictions, and adapts as operators give feedback.

The system is software-first: a Python simulator stands in for physical sensors, and real IoT
hardware replaces it later without changes downstream (same MQTT contract).

## 2. System context

```
                ┌──────────────────────┐
                │  Sensor simulator    │  (Planned)  ── later: real IoT gateways
                │  Python + paho-mqtt  │
                └──────────┬───────────┘
                           │ MQTT  plant/{site}/{asset}/telemetry
                           ▼
                ┌──────────────────────┐
                │ Eclipse Mosquitto    │  (Built: compose service)
                └──────────┬───────────┘
                           │ subscribe
                           ▼
┌──────────────┐   ┌──────────────────────────────┐   ┌───────────────────────┐
│ Web (Next.js)│◄──┤  API service (FastAPI)       ├──►│ PostgreSQL+TimescaleDB│
│ Mobile (Expo)│   │  REST + WebSocket (planned)  │   │ (Built: compose)      │
└──────────────┘   │  ingestion worker (planned)  ├──►│ Redis (Built: compose)│
                   │  inference (planned)         │   └───────────────────────┘
                   └──────────────┬───────────────┘
                                  │ loads exported artefacts
                                  ▼
                   ┌──────────────────────────────┐
                   │ ML package (planned)         │
                   │ PyTorch · scikit-learn ·     │
                   │ XGBoost · SHAP               │
                   └──────────────────────────────┘
```

## 3. Repository layout

| Path | What | Status |
|---|---|---|
| `apps/web` | Next.js 16 (App Router), React 19, TypeScript strict, Tailwind v4, shadcn/ui, React Three Fiber | Built (foundation) |
| `apps/mobile` | Expo SDK 58, React Native, Expo Router, TypeScript strict | Built (foundation) |
| `services/api` | FastAPI, SQLAlchemy 2 (async), Pydantic v2, Alembic, Redis client | Built (foundation) |
| `services/simulator` | MQTT sensor simulator | Planned |
| `ml` | Training/evaluation package | Planned |
| `infra` | Mosquitto config, Postgres init SQL | Built |
| `docker-compose.yml` | db, redis, mqtt, api | Built (not yet run — see README) |
| `.github/workflows/ci.yml` | Lint, types, tests, builds | Built |

**Why not npm workspaces?** Next.js and Expo pin different React/React Native toolchains;
hoisting them into one `node_modules` causes subtle version conflicts. Each app owns its
dependencies; the root `package.json` is only a task runner.

## 4. Backend (`services/api`)

```
app/
  main.py              create_app(): CORS, lifespan, router mounting
  core/config.py       pydantic-settings; every secret/URL from environment
  core/logging.py
  db/base.py           DeclarativeBase with deterministic constraint naming
  db/session.py        lazy async engine (API boots even if DB is down)
  models/              ORM models (empty)
  schemas/             Pydantic I/O models
  api/v1/router.py     versioned router
  api/v1/routes/       one module per resource
migrations/            Alembic (async template), URL from DATABASE_URL
```

**Built endpoints** (all under `/api/v1` unless noted)

| Method | Path | Behaviour |
|---|---|---|
| GET | `/healthz` (root) | Liveness only (`{"status":"alive"}`) |
| GET | `/health` | Probes PostgreSQL (`SELECT 1`) and Redis (`PING`) with timeouts; `ok` or `degraded` |
| GET, POST | `/sites` | List (`q`, `limit`, `offset`) / create |
| GET, PATCH, DELETE | `/sites/{id}` | Read / partial update / delete (409 while it has assets) |
| GET, POST | `/assets` | List (`site_id`, `asset_type`, `status`, `q`) / create |
| GET, PATCH, DELETE | `/assets/{id}` | Read / update (site is immutable) / delete (409 while it has sensors) |
| GET, POST | `/sensors` | List (`asset_id`, `sensor_type`, `is_active`) / create |
| GET, PATCH, DELETE | `/sensors/{id}` | Read / update (asset is immutable) / delete (409 once it has readings — deactivate instead) |
| GET | `/sensors/{id}/readings` | Raw readings in `[start, end)`, max 7-day window, oldest first, `truncated` flag |
| GET | `/docs` (root) | OpenAPI UI (disabled when `ENVIRONMENT=production`) |

**API conventions**

- Lists return `{items, total, limit, offset}`; `limit` is 1–100 (default 50).
- Tags and site codes are normalised to upper case (`pmp-01` → `PMP-01`) and unique per parent.
- PATCH bodies reject unknown fields and `null` for required fields; optional fields accept `null`.
- Errors: 404 unknown id · 409 duplicate tag/code or delete blocked by children ·
  422 validation (including sensor threshold ordering).
- Deletes never cascade. History is protected by `ON DELETE RESTRICT`; retire equipment with
  `status=decommissioned` and sensors with `is_active=false`.

**Design decisions**

- *Lazy engine.* Dependencies are probed, not assumed; the UI shows real state.
- *Async throughout* (asyncpg, redis.asyncio) — ingestion will be I/O-bound.
- *Strict typing:* `mypy --strict`, Ruff with security (`S`) and async (`ASYNC`) rules.

## 5. Data model

```
sites 1 ──< assets 1 ──< sensors 1 ──< sensor_readings
(code)      (site_id, tag)   (asset_id, tag)   PK (sensor_id, time)
```

| Table | Kind | Status | Notes |
|---|---|---|---|
| `sites` | relational | **Built** | unique `code`, IANA `timezone` |
| `assets` | relational | **Built** | unique `(site_id, tag)`; type & status as VARCHAR + CHECK; rated power/speed > 0 |
| `sensors` | relational | **Built** | unique `(asset_id, tag)`; unit, sampling rate, mount point; thresholds with CHECK `alarm_low ≤ warn_low < warn_high ≤ alarm_high` |
| `sensor_readings` | Timescale hypertable | **Built** | 1-day chunks, compressed after 7 days (segment by `sensor_id`); plain table when TimescaleDB is absent |
| `readings_1m` | continuous aggregate | Planned (M2) | min/max/avg per minute for dashboards |
| retention policy | — | Planned | decide once real data volumes are known |
| `anomalies` | relational | Planned (M3) | detector, score, window, SHAP top features, operator verdict |
| `maintenance_events` | relational | Planned (M4) | work orders, failures — ground truth for RUL |
| `model_versions` | relational | Planned (M3) | artefact URI, metrics, training data window |

Design notes:

- **Enums as VARCHAR + CHECK**, not native PostgreSQL enums, so adding a value is a one-line
  constraint change.
- **Thresholds are validated twice**: in the API (PATCH checks the *merged* stored + new values)
  and by database CHECK constraints for any writer that bypasses the API.
- **No surrogate key on readings.** `(sensor_id, time)` is the natural key and the index that
  per-sensor time-range queries use; it also rejects duplicate samples.

## 6. Frontend

**Web** — dark industrial design system defined as CSS tokens in
`apps/web/src/app/globals.css` (deep navy surfaces, blue primary, cyan accent, Geist / Geist Mono).
shadcn/ui components consume the tokens. The 3D twin (`components/twin/`) is a client-only R3F
canvas loaded with `next/dynamic({ ssr: false })`.

**Mobile** — field companion (alerts, asset health). Palette mirrored in
`apps/mobile/src/constants/theme.ts`.

Both clients talk only to the API; the API base URL is a public build-time variable
(`NEXT_PUBLIC_API_URL`, `EXPO_PUBLIC_API_URL`) and never carries secrets.

## 7. ML approach (Planned)

1. **Anomaly detection** — Isolation Forest on engineered features (baseline, explainable);
   LSTM autoencoder on raw multivariate windows (reconstruction error as score).
2. **Predictive maintenance** — XGBoost regressor for RUL on rolling-window features; SHAP
   values stored per prediction and shown in the UI.
3. **Self-learning loop** — operator confirms/rejects anomalies → labels feed scheduled
   retraining → new model version is evaluated against the previous one before promotion.

## 8. Security

- No secrets in code or compose files; `.env` is git-ignored, `.env.example` holds placeholders.
- API container runs as a non-root user.
- CORS origins are an explicit allow-list from configuration.
- Mosquitto allows anonymous access **for local development only** — must be locked down
  (password file, ACLs, TLS) before any shared deployment.
- **Not yet built: authentication/authorisation** (planned: JWT with role-based access for
  operator / engineer / admin). Since milestone 1 the API has *write* endpoints with no auth —
  anyone who can reach it can create, change or delete configuration. Keep it on localhost
  until milestone 6.

## 9. Roadmap

| Milestone | Scope |
|---|---|
| 0 — Foundation | ✅ Monorepo, three apps booting, compose, CI, docs |
| 1 — Domain + storage | ✅ Site/asset/sensor models, migration 0001, Timescale hypertable, CRUD + readings API, seed |
| 2 — Telemetry | MQTT simulator, ingestion worker, WebSocket live stream, web charts |
| 3 — Anomaly detection | Feature pipeline, Isolation Forest + LSTM AE, anomaly API/UI |
| 4 — Predictive maintenance | RUL model, SHAP explanations, maintenance views |
| 5 — Twin binding | Sensor values drive 3D model state (colour, vibration, alerts) |
| 6 — Auth + mobile alerts | JWT/RBAC, push notifications |
| 7 — Hardware | ESP32/gateway publisher on the same MQTT contract |
