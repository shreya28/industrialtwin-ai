# IndustrialTwin AI

**Self-learning industrial digital twin for predictive maintenance, anomaly detection and adaptive operational optimisation.**

IndustrialTwin AI mirrors rotating industrial equipment (pumps, motors, compressors, fans,
gearboxes) as a live digital twin, learns each machine's normal behaviour from sensor telemetry,
flags anomalies, predicts remaining useful life, and explains every prediction. It is
software-first: simulated machines today, real IoT hardware later over the same MQTT contract.

> **Current stage: Milestone 11 — Enterprise integrations.** External MQTT brokers, OPC UA
> servers, weather providers and a labelled simulated connector feed the same validated,
> de-duplicated ingest path as built-in telemetry. Authorised applications use a scoped,
> rate-limited and audited public REST API with API keys; signed webhooks push critical alerts,
> incidents, work-order and machine-status changes with retries and a delivery log; machine and
> sensor metadata can be imported from CSV (create-only, previewed) and data exported. **All of
> this was verified against simulated external systems only.**
> Builds on **Milestone 10 — AI Copilot.** People ask questions about their machines,
> sites and maintenance in plain language. Answers come only from records the user can
> already see, fetched through permission-checked tools, and each one lists its sources.
> The Copilot also explains machine diagnoses (facts, predictions and interpretation kept
> apart) and drafts work orders that a person confirms. It never controls machinery.
> **Without an LLM API key it answers from records only; no live model has been verified
> yet.** Milestones 8 and 9 added sign-in, multi-site access control and analytics (below).
> Builds on **Milestone 7 — intelligent alerting, incidents and predictive maintenance
> workflows.** An alert engine turns sensor limits, offline machines, sustained failure risk,
> predicted wear / remaining life and anomaly episodes into deduplicated alerts that escalate,
> and resolve themselves when the condition clears. People acknowledge alerts, escalate them
> into incidents (open → acknowledged → investigating → resolved → closed, with assignment,
> notes and a full timeline), and turn the models' maintenance recommendations into work
> orders (pending → scheduled → in progress → completed). In-app notifications and an audit log
> cover every change. Email and push notifications are not built.
> Builds on **Milestone 6 — digital-twin simulation and optimisation.** The Simulation
> Lab runs what-if scenarios on a machine's twin, compares them with the current operating
> point, searches for operating points that balance energy, machine health, efficiency and
> downtime risk, explains its recommendations, and compares a reinforcement-learning
> controller with conventional baselines. **Everything in the lab is simulated;** physical
> machine control is disabled and nothing is sent to any machine.
> Builds on **Milestone 5 — anomaly detection and adaptive model learning.** Multivariate
> detectors compare every machine with its normal behaviour at the current load, classify
> what they see as known, unseen or uncertain, explain it with SHAP sensor contributions,
> monitor data and error drift, and manage model versions with gated promotion and rollback.
> And on **Milestone 4 — AI-powered predictive maintenance.** Ten simulated machines
> publish correlated sensor data over MQTT. The API validates and stores every reading,
> evaluates machine states and streams them over WebSockets. A 3D factory floor mirrors every
> machine live. Models trained on the stored history (Random Forest, XGBoost and Gradient
> Boosting, compared with simple baselines) estimate each machine's wear, its 24 h failure
> risk and its remaining life, and forecast the next hour of temperature and vibration.
> **All training and evaluation data is synthetic** (simulated run-to-failure histories). The
> results show the pipeline works; they are not validated on real equipment. See
> [ml/README.md](ml/README.md). Nothing below is described as
> working unless it has been tested — see [docs/MILESTONES.md](docs/MILESTONES.md).

## Tech stack

| Layer | Technology |
|---|---|
| Web | Next.js 16 · React 19 · TypeScript (strict) · Tailwind CSS v4 · shadcn/ui · Recharts · React Three Fiber |
| Mobile | Expo SDK 58 · React Native · Expo Router · TypeScript (strict) |
| API | Python 3.13 · FastAPI · SQLAlchemy 2 (async) · Pydantic v2 · Alembic · WebSockets |
| Data | PostgreSQL 17 + TimescaleDB · Redis |
| IoT | MQTT 3.1.1 · Eclipse Mosquitto · aiomqtt · Python machine simulator |
| ML | scikit-learn · XGBoost · SHAP · Gymnasium + Stable-Baselines3 PPO (PyTorch, offline RL training only) |
| DevOps | Docker Compose · GitHub Actions (unit, integration and full-stack e2e) |

## How it works

```
 simulator (10 machines)                3D digital twin · dashboard · mobile
   physics model + fault scenarios                  ▲  REST snapshot
        │ MQTT QoS 1                                 │  + WebSocket live events
        ▼ industrialtwin/{factory}/{machine}/telemetry
   Mosquitto ──────────────────────────────►  API (FastAPI)
        ▲ simulator/command · simulator/status   ├─ validate → evaluate state → batch insert
        └─────────────────────────────────────── ├─ machine_readings (TimescaleDB hypertable)
                                                 ├─ machine_states, offline watchdog
                                                 └─ /ws/live fan-out
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Repository structure

```
industrialtwin-ai/
├── apps/
│   ├── web/                       # Next.js: 3D digital twin, monitoring, simulator control
│   └── mobile/                    # Expo field companion app
├── services/
│   ├── api/                       # FastAPI: REST, MQTT ingestion, WebSocket stream
│   └── simulator/                 # MQTT machine simulator + fleet.json (10 machines)
├── libs/python/industrialtwin-common/   # shared MQTT service, topics, message schemas
├── ml/                            # predictive-maintenance training, evaluation, inference
├── infra/                         # Mosquitto config, Postgres init SQL
├── scripts/e2e_smoke.sh           # full-stack end-to-end test (Docker)
├── docs/                          # ARCHITECTURE.md, MILESTONES.md
└── docker-compose.yml             # db, redis, mqtt, api-init, api, simulator, web
                                   # (+ historian, trainer under the "ml" profile)
```

## Quick start — everything in Docker

Requires Docker Desktop.

```bash
cp .env.example .env
```

Edit `.env` and replace `change-me` (the database password). Then:

```bash
docker compose up -d --build
```

This starts TimescaleDB, Redis and Mosquitto, applies migrations and registers the 10-machine
fleet (`api-init`), then starts the API, the simulator and the web app.

Everything except the health check needs a sign-in (milestone 8). Create the first
organization admin; it asks for a password of at least 12 characters:

```bash
docker compose exec api python -m app.scripts.create_admin --email you@example.com --name "Your Name"
```

Then sign in at http://localhost:3000/login and invite everyone else from Settings → Team.

| What | Where |
|---|---|
| **Fleet overview** (after sign-in) | http://localhost:3000/fleet |
| **3D digital twin** | http://localhost:3000/twin |
| Live monitoring dashboard | http://localhost:3000/monitoring |
| Simulator control panel | http://localhost:3000/simulator |
| API docs (OpenAPI) | http://localhost:8000/docs |
| API health (postgres, redis, mqtt) | http://localhost:8000/api/v1/health |

Verify the whole pipeline automatically (the same script CI runs):

```bash
scripts/e2e_smoke.sh
```

Stop everything (add `-v` to also delete the data volumes):

```bash
docker compose down
```

## Quick start — local processes (no Docker)

Useful for development. You need PostgreSQL (e.g. [Postgres.app](https://postgresapp.com); TimescaleDB
optional) and an MQTT broker on port 1883 — Mosquitto, or the pure-Python
[amqtt](https://pypi.org/project/amqtt/) broker if you can't install Mosquitto (dev only, see notes).

**1. Install** (creates the Python virtualenvs and installs the shared library):

```bash
npm run install:all
```

**2. Configure** — copy the templates and point `DATABASE_URL` at your PostgreSQL:

```bash
cp services/api/.env.example services/api/.env
```

```bash
cp apps/web/.env.example apps/web/.env.local
```

**3. Create the schema and register the fleet** (both idempotent):

```bash
npm run db:migrate
```

```bash
npm run fleet:register
```

Create the first organization admin (it prompts for a password):

```bash
cd services/api && .venv/bin/python -m app.scripts.create_admin --email you@example.com --name "Your Name"
```

**4. Run each in its own terminal** — broker first:

```bash
npm run dev:broker
```

```bash
npm run dev:api
```

```bash
npm run dev:sim
```

```bash
npm run dev:web
```

Then sign in at http://localhost:3000/login and open http://localhost:3000/monitoring. If the broker or API restarts, the simulator, API
and dashboard reconnect automatically.

## The simulator

Ten machines in [`services/simulator/fleet.json`](services/simulator/fleet.json) — two each of
pump, motor, compressor, fan and gearbox, with different ratings, speed control (VFD or fixed),
starting health and operating limits. Readings come from a physics model, not random numbers:
utilisation drives speed (VFD), speed drives power (affinity laws for pumps and fans), power
drives current and — through a thermal lag — temperature; vibration grows with speed² and with
degradation. Operating limits were calibrated from simulated healthy running.

| Scenario | Behaviour | Typical outcome |
|---|---|---|
| `overheating` | cooling fails over ~15 min | temperature → warning → critical |
| `bearing_wear` | vibration grows over ~30 min, friction heat | vibration critical |
| `pressure_drop` | sudden leak / loss of prime (15 s); pumps cavitate | pressure critical, power drops |
| `power_surge` | electrical load nearly doubles over ~2 min | current/power/temperature high |
| `comm_failure` | machine stops publishing | OFFLINE after 10 s |
| `degradation` | health declines over ~1 h; everything drifts | vibration/temperature rise |
| `sensor_disconnect` | one sensor reports no value | WARNING (no data) |

Control it from the dashboard or the API (`/api/v1/simulator/*`). Commands go over MQTT and the
API only returns success once the simulator has acknowledged them.

**Machine states** (evaluated by the API against each machine's limits): `normal`,
`degraded` (in the last quarter of the band before a warning limit), `warning` (past a warning
limit, or a sensor stopped reporting), `critical` (past an alarm limit), `offline` (no telemetry
for 10 s).

## The 3D digital twin

`/twin` shows Plant A as a 3D factory floor (React Three Fiber) with the ten machines from the
backend, each a recognisable procedural model built from Three.js geometry (no external
assets): end-suction pump, induction motor, packaged screw compressor with air receiver, axial
fan, parallel-shaft gearbox. Drag to rotate, right-drag to pan, scroll to zoom, click a machine
(or its label, or the list) to select it — the camera eases to it and a panel shows its live
values, simulator health, trends, recent state changes and a link to its machine page
(`/machines/{id}`).

**What drives the scene — only backend data.** The page loads the machine list, each machine's
limits and the fleet KPIs over REST, then applies `/ws/live` events. There is no client-side
data generation. On every WebSocket reconnect the snapshot is fetched again.

| Visual | Driven by |
|---|---|
| Status beacon and floor ring colour (critical beacons pulse) | machine `state` from the API |
| Rotor / impeller / fan speed | live `rpm` (relative speeds preserved: a 60 rpm kiln gearbox turns 50× slower than a 3000 rpm pump) |
| Body shake | live vibration relative to the machine's limits (barely visible when healthy) |
| Body colour | view mode: neutral (Normal), state colour (Machine health), or a sequential blue scale of temperature / vibration relative to the machine's own warning and alarm limits |

Changes ease in over ~0.3–1.2 s (colours, spin-up/run-down), so updates are smooth.

**View modes:** Normal · Temperature · Vibration · Machine health, each with a legend; with a
machine selected, the temperature/vibration legend shows its actual warning and alarm values.

**State colours** (fixed palette, always with an icon and label): normal green, degraded amber,
warning orange, critical red, offline grey.

**Adding a machine type:** add the type to the backend `AssetType` enum (and simulator, if it
should be simulated), then in the web app add a model to `components/twin/models.tsx`
(`MODEL_BY_TYPE`), its label height to `MODEL_HEIGHT` and a zone to `ZONES` in `lib/twin.ts`.
Machines of a known type are placed automatically; unknown types appear in an "Unassigned bay"
with a generic model, so new equipment is never silently hidden.

## Predictive maintenance (AI Insights)

The **AI Insights** page (`/insights`) has three parts:

- **Fleet risk:** every machine ranked by predicted failure risk.
- **Machine forecast:** the selected machine's measured temperature and vibration, followed
  by the model's 15/30/60-minute forecast with an 80% band.
- **Model performance:** test metrics for each candidate model and baseline, on held-out
  machine lives.

The machine pages show the same prediction. In the 3D twin, the **Failure risk** view colours
each machine by its risk level, labels flag elevated and high risk, and the side panel shows
the model's health estimate next to the simulator's ground truth.

The models need labelled history. With Docker:

```bash
docker compose --profile ml run --rm historian   # replay simulated run-to-failure lives
docker compose --profile ml run --rm trainer     # train + evaluate into the "models" volume
```

The API reloads the new model by itself and predicts every 60 s. A machine needs 30 min
of current data before it gets a prediction. Methodology, features, leakage controls, results
and limitations are in [ml/README.md](ml/README.md). Each trained bundle also writes its own
`MODEL_CARD.md` with the metrics it achieved.

## Anomaly intelligence (milestone 5)

The **Anomalies** page (`/anomalies`) shows:

- **Summary:** total, critical and warning anomaly episodes, investigation alerts, machines
  that are unusual right now, drift events and out-of-distribution episodes.
- **Fleet now:** each machine's current status.
- **Anomaly timeline:** episodes started per hour.
- **Episodes:** each with its sensor-contribution analysis (SHAP).
- **Drift events:** PSI, Kolmogorov–Smirnov and ADWIN.
- **Model adaptation:** versions, gate results, and promotion/rollback history.

Machine pages show the latest assessment and episodes. The 3D twin has an **Anomalies**
view mode and flags machines with an investigation alert.

New models trained after the first are **candidates**. They are compared with the champion
on machine lives neither model has seen, and served only after an explicit, gated
promotion:

```bash
docker compose --profile ml run --rm trainer                       # trains a candidate
docker compose --profile ml run --rm trainer industrialtwin-models --models /models status
docker compose --profile ml run --rm trainer industrialtwin-models --models /models promote <version> --reason "..."
```

Methods, results, the investigation of the M4 fast fault, and limitations are in
[ml/README.md](ml/README.md#milestone-5--anomaly-detection-drift-and-adaptive-learning).

## Simulation Lab (milestone 6)

The **Simulation Lab** (`/simulation`) has four tabs for the selected machine:

- **What-if:** change load, VFD speed (VFD machines only) and ambient temperature, optionally
  add an abnormal condition (degradation, bearing wear, overheating, pressure drop, power
  surge), and compare temperature, vibration, pressure, RPM and power with the current point,
  plus the failure-risk model's view of both.
- **Optimisation:** weight energy, machine health, operational efficiency and downtime risk;
  the twin simulates every allowed operating point, keeps those that meet the demand inside
  every warning limit, and recommends the best trade-off (or says to keep the current point).
- **RL control:** a PPO agent trained on the twin against two conventional controllers, on
  the same held-out simulated shifts, all behind the same safety shield.
- **Saved runs:** saved what-if and optimisation runs, side by side.

Machine pages show the recommendations for the current point; the 3D twin's machine panel
links into the lab. Train the RL agents (2–5 minutes per machine in Docker on a laptop CPU):

```bash
docker compose --profile ml run --rm rl-trainer
```

The twin is the same physics model that generates this project's synthetic telemetry, so
results describe that model, not a real machine. Methods and measured results, including
where the RL agent does worse than a simple controller, are in
[ml/README.md](ml/README.md#milestone-6--digital-twin-simulation-and-optimisation).

## Alerting, incidents and maintenance (milestone 7)

- **Operations** (`/operations`): counts of unresolved critical issues, active alerts by
  severity, open incidents and pending/overdue work orders; tabs for **Alerts**, **Incidents**
  and **Machines** (alert/incident/maintenance history per machine). Team and the audit log
  moved to Settings in milestone 8.
  Every list filters, searches, sorts and pages on the server.
- **Alerts** come from the alert engine (every 15 s, or *Evaluate now*): sensor limits via the
  machine state (degraded → info, warning → warning, critical → critical), offline machines
  (high), failure risk high/elevated on **two consecutive** predictions (high/warning),
  predicted wear and remaining life (RUL ≤ 24 h critical, ≤ 72 h high; wear ≥ 0.6 high,
  ≥ 0.4 warning) and open anomaly episodes (one alert per episode). One unresolved alert per
  machine and condition, enforced by a partial unique index; an alert that worsens after
  being acknowledged becomes active again; when the condition is gone for 60 s it resolves
  itself. Each alert links to where it came from on the machine page and says whether it was
  raised from **simulated** telemetry.
- **Incidents** (`/incidents/{id}`) are opened from alerts or by hand, assigned to people,
  and moved through open → acknowledged → investigating → resolved (resolution required) →
  closed; resolved incidents can be reopened. The timeline records every status change,
  assignment, note, linked alert and work order; time to acknowledge and resolve are shown.
- **Maintenance** (`/maintenance`) lists what the predictive models recommend now (wear,
  sustained failure risk, known-fault anomalies) with a priority and due date, and creates a
  work order from a recommendation in one click (a recommendation with an open work order is
  hidden and can't be ordered twice). Work orders are scheduled (date required), started and
  completed (notes required); technicians are reminded 24 h before the due date. Machine pages
  show active alerts, open incidents, open work orders and the full timeline.
- **Notifications** (bell in the top bar): critical alerts, incident assignments and status
  changes, high/critical incidents, work-order assignments and due-date reminders, with unread
  counts and mark-as-read. **In-app only** — the delivery layer has a channel interface for
  email and push, but neither is implemented.
- **People:** since milestone 8, changes are attributed to the signed-in user and the
  notification bell shows your own inbox. Team and the audit log moved to Settings (see below).

**Database migration:** milestone 7 adds migration `0007` (users, alerts, incidents, work
orders, their event histories, notifications and the audit log; existing tables are
unchanged). Docker Compose applies it on start (`api-init`), but only if that image is
rebuilt too: use `docker compose up -d --build`, or include `api-init` when building by
service (`docker compose build api api-init`). Locally:

```bash
cd services/api && .venv/bin/alembic upgrade head
```

Alert thresholds use the predictive models, which were trained on simulated data; tune
`ALERT_INTERVAL_S`, `ALERT_CLEAR_HOLD_S` and `MAINTENANCE_NOTICE_H` (see
[services/api/.env.example](services/api/.env.example); Docker Compose reads them from the root
`.env`). API reference:
[services/api/README.md](services/api/README.md#operations-api-milestone-7).

## Sites, fleet and access control (milestone 8)

- **Sign-in.** Accounts are created by invitation. An admin or site manager invites someone
  from Settings → Team and passes on the one-time link; it expires after 72 h, and **no email
  is sent**. The invitee chooses a password (at least 12 characters) and is signed in.
  Sessions last 12 h, in an httpOnly cookie.
- **Roles.** The roles are Organization admin, Site manager, Maintenance engineer, Operator
  and Viewer. Each person also has the sites they work on. What each role may do, how the API
  answers (401/403/404/409) and how the live stream is filtered:
  [docs/ROLES_AND_PERMISSIONS.md](docs/ROLES_AND_PERMISSIONS.md). The UI hides what your role
  can't do, but the API enforces it either way.
- **Sites.** An organization has sites; machines and everything about them belong to a site.
  Use the header selector to work on one site or all of yours. Settings → Organization & sites
  creates, edits, archives (read-only, history kept) and restores sites.
- **Fleet** (`/fleet`) compares sites from recorded data: machines by state, health, failure
  risk and the riskiest machine, energy (kWh from the power history), utilisation, alerts,
  incidents and maintenance. Filters: site, machine type, health state and date range.
  Metrics the platform has no data for (OEE, energy cost) are listed as **unavailable**,
  never estimated.
- **Audit log** (Settings → Audit log) covers sign-ins, invitations, role and site changes,
  configuration, alerts, incidents and maintenance. It is append-only: the database rejects
  updates and deletes.

**Database migration:** `0008` moves the existing site and people into one organization
(`default`). Milestone 7 roles become site manager, maintenance engineer or operator, with
access to every existing site. Those people have no password yet: reissue their invitation from
Settings → Team. Rebuild `api-init` so Compose applies it: `docker compose up -d --build`.
Settings: `SESSION_TTL_HOURS`, `INVITATION_TTL_HOURS`, `LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_S`,
`PLATFORM_ORG_SLUG`, `WEB_BASE_URL` (see [services/api/.env.example](services/api/.env.example)).

## Analytics and energy intelligence (milestone 9)

**Analytics** (`/analytics`) turns stored telemetry into energy and operational figures, using
15-minute rollups that a background job keeps current every minute. Every figure, threshold and
limitation is defined in [docs/ANALYTICS.md](docs/ANALYTICS.md).

- **Filters.** Date range (presets or custom, up to a year), site, machine type and machine.
  Periods are hourly, daily, weekly or monthly. The breadcrumb drills down organization → site →
  machine, and filters are kept in the URL so a view can be shared.
- **Energy.** kWh per period and site, average and peak power, data coverage, kWh per running
  hour, load profile by hour of day, peak hours and a machine ranking.
  - Gaps are never filled: coverage shows how much telemetry is missing.
  - No tariff is applied, so no cost is shown.
- **Operations.**
  - Availability, utilisation, downtime and time outside limits.
  - Degradation trend from the predictive-maintenance model.
  - Failures, plus MTBF and MTTR once there is enough history.
  - Work orders.
- **Insights and recommendations.**
  - The selected range is compared with the 14 days before it. Flags cover higher energy at the
    same load, availability drops, more time outside limits, worsening health and recurring
    anomalies. Each flag is explained, carries its evidence and links any open alert already
    covering it.
  - Recommendations can be accepted, optionally creating a work order, then rejected or
    completed. They are ranked by severity × impact × confidence.
- **Optimisation.** Compares each machine's current operating point with the Simulation Lab
  optimiser's best point, with adjustable weights.
  - Every optimised figure is labelled simulated, and measured power is shown beside it.
  - Nothing is sent to any machine.
- **Exports.** CSV for each view, plus a printable report (`/analytics/report`, Print → PDF)
  with the same figures.

**Database migration:** `0009` adds `machine_rollups`, `analytics_jobs` and
`analytics_recommendations`, and a BRIN index on `machine_readings.received_at`. It only adds
objects. The first rollup run backfills the stored history.

**Settings:** `ANALYTICS_ENABLED`, `ANALYTICS_INTERVAL_S` and `RECOMMENDATION_INTERVAL_S`.

## AI Copilot (milestone 10)

**Copilot** (`/copilot`, plus *Ask Copilot* buttons on the fleet, machine, alert, incident and
analytics pages) answers questions such as "Which machine has the highest failure risk?",
"Compare energy consumption across sites for the last 7 days" or "What changed on PMP-101 in
the last 24 hours?". Design, security and limits are in [docs/COPILOT.md](docs/COPILOT.md).

- **Grounded.**
  - Answers come from 20 read-only tools that call the existing API as the signed-in user, so
    roles and sites apply as everywhere else.
  - Every answer lists its sources (machines, predictions, alerts, incidents, work orders,
    analytics) with timestamps and links.
  - It says when data is missing, and flags record numbers it cannot trace to a source.
- **Explainable diagnosis.** On a machine page, *Diagnose* keeps measured facts, model
  predictions (with confidence and age) and missing evidence apart. AI interpretation is added
  only when a model is configured, and is labelled as interpretation.
- **Maintenance assistant.** Predictive-maintenance and analytics recommendations, with their
  evidence, are shown beside open work orders. A work order is drafted, reviewed, and created
  only when the user confirms (and only for roles that may manage work orders).
- **Charts.** Bar and line charts from the analytics endpoints, with date, site and machine
  filters and a table view.
- **Conversations.** Several per user, private to that user, with search, rename, delete and
  retry. Answers drawn from a site the user can no longer access are withheld.
- **Usage.** Tokens, latency, errors and estimated cost per user, and per organization for
  admins. There are per-user request and daily token limits.
- **Without an API key**, answers list the matching records without interpretation and cost
  nothing.

**Database migration:** `0010` adds `copilot_conversations`, `copilot_messages` and
`copilot_usage`. It only adds tables.

**Settings:** `ANTHROPIC_API_KEY` (optional), `COPILOT_ENABLED`, `COPILOT_PROVIDER`,
`COPILOT_MODEL`, `COPILOT_FAST_MODEL`, `COPILOT_TIMEOUT_S`, `COPILOT_REQUESTS_PER_MINUTE`,
`COPILOT_DAILY_TOKEN_LIMIT` and more (see [docs/COPILOT.md](docs/COPILOT.md#configuration)).

## Integrations (milestone 11)

**Integrations** (`/integrations`) connects the platform to external systems. Design, setup,
the webhook signature recipe, migration steps and limitations are in
[docs/INTEGRATIONS.md](docs/INTEGRATIONS.md).

- **Connectors.** MQTT brokers (TLS by default, topic/payload mapping), OPC UA servers (polled
  nodes) and a simulated connector, each tied to one site. Readings pass through the same
  validation, de-duplication, alerting and analytics as built-in telemetry. Malformed and
  duplicate data is counted and reported; failed sessions reconnect with back-off.
- **Weather.** Open-Meteo or OpenWeatherMap observations per site. Requests are made only when
  the source is fully configured; nothing is estimated.
- **Public API** (`/api/v1/public`). API keys with scopes, sites, expiry and a per-minute rate
  limit; hashed and shown once; every request logged. Keys never reach internal or admin routes.
- **Webhooks.** Signed (HMAC-SHA256), retried with back-off, de-duplicated, logged per delivery,
  with a test action, manual retry and secret rotation. HTTPS public targets only.
- **CSV.** Create-only imports of machines and sensors with a row-level preview; exports of
  machines, sensors, alerts, incidents, work orders and weather.
- **Health.** Status, last sync, errors and ingestion volume per integration, plus Prometheus
  metrics at `/api/v1/integrations/metrics`.
- **Credentials** live only in `ITW_SECRET_*` environment variables on the API server;
  integrations store the variable's name.

**Database migration:** `0011` adds seven tables (integrations, events, weather, API keys and
requests, webhook endpoints and deliveries). It only adds tables.

**Settings:** `INTEGRATIONS_ENABLED`, `INTEGRATIONS_SECRET_KEY` (needed for webhooks),
`API_KEY_REQUESTS_PER_MINUTE`, `WEBHOOK_*` and more (see
[docs/INTEGRATIONS.md](docs/INTEGRATIONS.md#11-environment-variables)).

## Production readiness (milestone 12)

Milestone 12 hardens the platform for deployment on a single Linux server behind HTTPS. Guides:
[DEPLOYMENT.md](docs/DEPLOYMENT.md), [OPERATIONS.md](docs/OPERATIONS.md),
[BACKUP_AND_RECOVERY.md](docs/BACKUP_AND_RECOVERY.md) and [SECURITY.md](docs/SECURITY.md).

- **Security review.** One high, four medium and three low findings were fixed and covered by
  regression tests:
  - an integration secret could be read across tenants;
  - connector SSRF;
  - webhook DNS rebinding;
  - no request body limit;
  - a rate-limit race;
  - and three low-severity issues.

  Open items are listed in SECURITY.md. This was not a third-party penetration test.
- **Observability.**
  - JSON logs with request and correlation IDs, and secrets redacted.
  - Prometheus `/metrics` (token-protected) for API latency and errors, workers, MQTT, ingest,
    WebSockets, ML inference and LLM usage.
  - `/readyz`, which checks the database, the migration head and the workers.
  - Unhandled errors return a generic message with the request ID.
- **Reliability.**
  - Background workers are supervised and restarted with back-off.
  - Database pool limits and an optional statement timeout.
  - Graceful shutdown.
  - The API refuses to start with unsafe production settings.
- **Deployment.**
  - `deploy/docker-compose.prod.yml`: only a Caddy proxy (automatic HTTPS) is published; the
    MQTT broker needs passwords and ACLs; containers get resource limits and `no-new-privileges`.
  - Staging and production env templates.
  - `scripts/deploy.sh`, which backs up first and waits for health.
- **Backups.** `scripts/backup_db.sh`, `restore_db.sh` (into a new database only) and
  `test_restore.sh`. A restore was tested on the development database.
- **CI/CD.**
  - Dependency audits (pip-audit, npm audit), secret scanning (gitleaks), Trivy config and
    image scans, shellcheck, Dependabot.
  - A deploy workflow that is off until `DEPLOY_ENABLED` is set and deploys only commits whose
    CI passed.
- **Performance.** Loading the chart library on demand cut `/copilot` first-load JS from
  363 KB to 96 KB (gzip). Hot database queries were measured and needed no changes.

## Mobile app (milestone 13)

`apps/mobile` is an Expo app for Android and iOS. It is built on the same API, accounts, roles
and sites as the web app; guide in [MOBILE.md](docs/MOBILE.md).

- **Sign-in.** A session token stored in the Keychain or Keystore. Expired or revoked sessions
  return to sign-in, and controls follow the user's role and sites.
- **Dashboard.** Health, active alerts, critical incidents, open maintenance, a site picker,
  trends and pull-to-refresh.
- **Machines.** Search, filters and sorting; live sensors over the WebSocket with reconnection;
  history charts (1 h, 24 h, 7 d); health and failure risk; anomalies; maintenance and
  incident history.
- **Alerts and incidents.** Acknowledge or resolve an alert, open an incident, change incident
  status (with a resolution), add notes, and view timelines.
- **Maintenance.** Assigned, pending, overdue and completed work orders; status changes
  (completion notes are required); notes.
- **Copilot.** The existing Copilot, asked from machine, alert, incident and work-order
  screens, with sources and retry.
- **Push notifications.** Critical alerts, incidents and maintenance reminders, sent through the
  Expo push service. Lock-screen text is generic, and tapping a notification opens the record.
  Push is enabled with `NOTIFICATION_CHANNELS=in_app,push`. It has not yet been tested on a
  real device.
- **Offline.** A read-only cache with stale-data and connection banners.

## Quality checks

```bash
npm run check
```

Runs lint (Ruff/ESLint), strict type checks (mypy `--strict`/`tsc`) and tests for every package.
Database tests need a disposable database — see [services/api/README.md](services/api/README.md).
CI additionally runs the API tests against TimescaleDB, builds the web app, and runs
`scripts/e2e_smoke.sh` against the full Docker Compose stack.

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| 0 | Foundation — monorepo, apps boot, compose, CI, docs | ✅ Done |
| 1 | Asset/sensor domain model, migrations, Timescale hypertable, CRUD API | ✅ Done |
| 2 | MQTT simulator, ingestion, machine states, WebSocket stream, live dashboard, simulator control | ✅ Done |
| 3 | Interactive 3D digital twin synchronised with live machine data | ✅ Done |
| 4 | Predictive maintenance: forecasts, degradation, failure risk, RUL (RF/XGBoost/GB vs baselines) | ✅ Done (synthetic data) |
| 5 | Anomaly detection (Isolation Forest, Mahalanobis, autoencoder), known/unseen/uncertain, SHAP, drift (PSI, KS, ADWIN), champion/challenger with gated promotion and rollback | ✅ Done (synthetic data) |
| 6 | Digital-twin simulation and optimisation: what-if, Simulation Lab, multi-objective optimisation, explained recommendations, RL control vs conventional baselines | ✅ Done (simulation only) |
| 7 | Intelligent alerting, incidents, predictive maintenance work orders, in-app notifications, audit log | ✅ Done (in-app notifications only) |
| 8 | Multi-site fleet management, organizations, sign-in, role- and site-based access control, append-only audit log | ✅ Done (invitation links, no email) |
| 9 | Analytics and energy intelligence: rollups, energy and operational KPIs, baseline insights, recommendations, baseline-vs-optimised comparison, CSV and printable reports | ✅ Done (simulated telemetry) |
| 10 | AI Copilot: grounded natural-language answers over permission-checked tools, explainable diagnosis, maintenance assistant with confirmed work orders, charts, conversations, usage and cost tracking, evaluation dataset | ✅ Done (grounded mode verified; no live model run) |
| 11 | Enterprise integrations: MQTT/OPC UA/simulated connectors, weather sources, public API with scoped keys, signed webhooks, CSV import/export, integration health | ✅ Done (simulated external systems only) |
| 12 | Production readiness: security review and fixes, observability, supervised workers, backups with a tested restore, hardened Docker deployment behind HTTPS, CI security scanning and a gated deploy workflow | ✅ Done (single-server deployment; no external penetration test) |
| 13 | Mobile app (Android/iOS): secure sign-in, dashboard, live machine monitoring, alerts/incidents/maintenance actions, Copilot, inbox, offline read cache, push notifications via Expo | ✅ Done (no device build or end-to-end push test yet) |
| 14 | Real IoT hardware over the same MQTT contract | Planned |

## Security notes

- No credentials are committed; all configuration is via environment variables.
- **Sign-in and access control (milestone 8):**
  - Every route except the health check needs a session. Passwords are scrypt-hashed, and
    sessions are random tokens stored only as hashes.
  - Sign-in is throttled. Cookie-authenticated changes from foreign origins are refused.
  - Access is checked per role and per site on the server, and the WebSocket is filtered per
    site. Details: [docs/ROLES_AND_PERMISSIONS.md](docs/ROLES_AND_PERMISSIONS.md).
  - Set `ENVIRONMENT=production` (or `SESSION_COOKIE_SECURE=true`) behind HTTPS so the cookie
    is Secure.
- **MQTT.** The development broker accepts anonymous clients. The production compose file
  (milestone 12) turns that off and adds a password file and ACLs. Never expose the
  development broker publicly. TLS for devices is described in
  [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
- Milestone 12 security review, fixes and open items: [docs/SECURITY.md](docs/SECURITY.md).
- The sign-in throttle is per API process. Use a single API replica, or add a shared store,
  before scaling out.
- Telemetry from unregistered machines is rejected, never auto-registered.
- **Integrations (milestone 11):** connector credentials stay in `ITW_SECRET_*` environment
  variables and are never stored or returned; API keys are stored hashed, scoped to sites, rate
  limited and work only on `/api/v1/public`; webhooks are HMAC-signed and sent only to public
  HTTPS targets without redirects. OPC UA connections support security policy *None* only, so
  use them on a trusted network. See [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md#12-limitations).
- `amqtt` is only suggested as a local stand-in broker. It does not keep sessions for anonymous
  clients (so readings published during an API restart are lost, unlike with Mosquitto) and it
  can deliver retained messages to non-matching wildcard subscriptions. Use Mosquitto for
  anything beyond quick local runs.
