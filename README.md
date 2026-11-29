# IndustrialTwin AI

**Self-learning industrial digital twin for predictive maintenance, anomaly detection and adaptive operational optimisation.**

IndustrialTwin AI mirrors rotating industrial equipment (pumps, motors, compressors) as a live
3D digital twin, learns each asset's normal behaviour from sensor telemetry, flags anomalies,
predicts remaining useful life, and explains every prediction. It is software-first: simulated
sensor data today, real IoT hardware later over the same MQTT contract.

> **Current stage: Milestone 1 — asset & sensor data model.** The apps run and talk to each
> other, and the API manages sites, assets and sensors in PostgreSQL/TimescaleDB. Telemetry
> ingestion, the simulator and the ML layers are designed but not yet built. See
> [Roadmap](#roadmap) — nothing below is described as working unless it is.

## Tech stack

| Layer | Technology |
|---|---|
| Web | Next.js 16 · React 19 · TypeScript (strict) · Tailwind CSS v4 · shadcn/ui · Three.js · React Three Fiber |
| Mobile | Expo SDK 58 · React Native · Expo Router · TypeScript (strict) |
| API | Python 3.13 · FastAPI · SQLAlchemy 2 (async) · Pydantic v2 · Alembic |
| Data | PostgreSQL 17 + TimescaleDB · Redis |
| IoT | MQTT · Eclipse Mosquitto · Python simulator *(planned)* |
| ML | PyTorch · scikit-learn · XGBoost · SHAP *(planned)* |
| DevOps | Docker Compose · GitHub Actions |

## Repository structure

```
industrialtwin-ai/
├── apps/
│   ├── web/                 # Next.js dashboard + 3D twin
│   └── mobile/              # Expo field companion app
├── services/
│   ├── api/                 # FastAPI service
│   └── simulator/           # MQTT sensor simulator (planned)
├── ml/                      # training & evaluation package (planned)
├── infra/
│   ├── mosquitto/           # broker config (dev)
│   └── postgres/init/       # enables TimescaleDB on first boot
├── docs/ARCHITECTURE.md     # system design
├── docker-compose.yml       # db, redis, mqtt, api
├── .env.example             # compose variables (copy to .env)
└── .github/workflows/ci.yml
```

## Prerequisites

- Node.js ≥ 20 (developed on 24) and npm
- Python ≥ 3.12 (developed on 3.13)
- Docker Desktop (for PostgreSQL, Redis, Mosquitto) — optional for UI-only work
- For the mobile app on a phone: the Expo Go app, or Xcode / Android Studio for simulators

## Quick start

### 1. Install dependencies

```bash
npm run install:all
```

### 2. Configure environment

```bash
cp .env.example .env
```

```bash
cp services/api/.env.example services/api/.env
```

```bash
cp apps/web/.env.example apps/web/.env.local
```

```bash
cp apps/mobile/.env.example apps/mobile/.env.local
```

Replace every `change-me` value. `.env*` files are git-ignored.

### 3. Start infrastructure (Docker)

```bash
npm run infra:up
```

### 4. Create the schema and (optionally) sample data

```bash
cd services/api && .venv/bin/alembic upgrade head
```

```bash
cd services/api && .venv/bin/python -m app.scripts.seed
```

The seed loads a fictional demo site with one pump, one motor and seven sensors — sample
configuration only, no readings.

No Docker? A local PostgreSQL works too (e.g. Postgres.app): point `DATABASE_URL` in
`services/api/.env` at it. TimescaleDB is optional; without it readings use a plain table.

### 5. Run the apps (separate terminals)

```bash
npm run dev:api
```

```bash
npm run dev:web
```

```bash
npm run dev:mobile
```

| App | URL |
|---|---|
| Web dashboard | http://localhost:3000 |
| API docs (OpenAPI) | http://localhost:8000/docs |
| API health | http://localhost:8000/api/v1/health |
| Mobile | Expo dev server — press `w` (web), `i` (iOS sim), `a` (Android), or scan the QR with Expo Go |

Without Docker running, the API still starts and the dashboards report PostgreSQL and Redis as
**unavailable** — that is the health check working, not a bug.

Alternatively run the whole backend in containers: `docker compose up -d --build`.

## Quality checks

```bash
npm run check
```

Runs, per app: Ruff lint + format, mypy `--strict`, pytest (API); ESLint + `tsc` (web, mobile).
CI runs the same plus `next build` and a Docker image build.

## What works today

- API boots with env-driven config; `/api/v1/health` probes PostgreSQL and Redis for real.
- Sites → assets → sensors data model with CRUD endpoints, filtering, pagination and
  integrity rules (unique tags, threshold ordering, no cascading deletes); a read endpoint for
  a sensor's raw readings. Readings are stored in a TimescaleDB hypertable when available.
  See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#4-backend-servicesapi) for the endpoint list.
- Web dashboard: dark industrial UI, live platform-status card, interactive 3D pump-skid model
  (geometry only — not yet bound to telemetry).
- Mobile app: dark-themed overview with the same live platform status.
- Docker Compose for TimescaleDB, Redis, Mosquitto and the API; CI workflow.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| 0 | Foundation — monorepo, apps boot, compose, CI, docs | ✅ Done |
| 1 | Asset/sensor domain model, migrations, Timescale hypertable, CRUD API | ✅ Done |
| 2 | MQTT simulator, ingestion worker, live WebSocket stream, charts | Next |
| 3 | Anomaly detection (Isolation Forest, LSTM autoencoder) | Planned |
| 4 | RUL prediction (XGBoost) with SHAP explanations | Planned |
| 5 | Bind live telemetry to the 3D twin | Planned |
| 6 | Auth (JWT/RBAC) and mobile push alerts | Planned |
| 7 | Real IoT hardware over the same MQTT contract | Planned |

Full design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Security notes

- No credentials are committed; all configuration is via environment variables.
- The Mosquitto config allows anonymous connections **for local development only**.
- Authentication is not implemented yet (milestone 6). The API's create/update/delete
  endpoints are open to anyone who can reach it — keep it on localhost; do not expose this
  stack publicly.
