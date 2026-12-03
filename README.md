# IndustrialTwin AI

**Self-learning industrial digital twin for predictive maintenance, anomaly detection and adaptive operational optimisation.**

IndustrialTwin AI mirrors rotating industrial equipment (pumps, motors, compressors, fans,
gearboxes) as a live digital twin, learns each machine's normal behaviour from sensor telemetry,
flags anomalies, predicts remaining useful life, and explains every prediction. It is
software-first: simulated machines today, real IoT hardware later over the same MQTT contract.

> **Current stage: Milestone 7 — intelligent alerting, incidents and predictive maintenance
> workflows.** An alert engine turns sensor limits, offline machines, sustained failure risk,
> predicted wear / remaining life and anomaly episodes into deduplicated alerts that escalate,
> and resolve themselves when the condition clears. People acknowledge alerts, escalate them
> into incidents (open → acknowledged → investigating → resolved → closed, with assignment,
> notes and a full timeline), and turn the models' maintenance recommendations into work
> orders (pending → scheduled → in progress → completed). In-app notifications and an audit log
> cover every change. **There is no sign-in yet:** the person you "act as" is not
> authenticated. Email and push notifications are not built.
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

| What | Where |
|---|---|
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

Then open http://localhost:3000/monitoring. If the broker or API restarts, the simulator, API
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
  severity, open incidents and pending/overdue work orders; tabs for **Alerts**, **Incidents**,
  **Machines** (alert/incident/maintenance history per machine), **Team** and the **Audit log**.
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
- **People and the acting user:** Operations → Team holds the people who can be assigned work
  (operator, technician, engineer, manager). Until authentication exists, the browser sends the
  person you choose under "Acting as" in an `X-Acting-User` header; it labels changes in the
  audit log and timelines and selects your notifications. It is **not** access control.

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
| 8 | Authentication (JWT/RBAC) replacing the asserted acting user; email and mobile push notifications | Planned |
| 9 | Real IoT hardware over the same MQTT contract | Planned |

## Security notes

- No credentials are committed; all configuration is via environment variables.
- **No authentication yet (milestone 8).** The REST write endpoints, the simulator controls and
  the WebSocket stream are open to anyone who can reach the API, and Mosquitto accepts
  anonymous clients. This is a local development setup — do not expose it publicly.
- The `X-Acting-User` header (milestone 7) is asserted by the client and **not verified**:
  anyone can act as anyone, and anyone can read any person's notifications. It exists only to
  attribute changes until authentication replaces it.
- Telemetry from unregistered machines is rejected, never auto-registered.
- `amqtt` is only suggested as a local stand-in broker. It does not keep sessions for anonymous
  clients (so readings published during an API restart are lost, unlike with Mosquitto) and it
  can deliver retained messages to non-matching wildcard subscriptions. Use Mosquitto for
  anything beyond quick local runs.
