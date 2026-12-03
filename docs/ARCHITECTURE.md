# IndustrialTwin AI — Architecture

> Status legend: **Built** = exists and is tested · **Planned** = designed, not yet implemented.

## 1. Purpose

IndustrialTwin AI is a self-learning digital twin for industrial rotating equipment. It ingests
sensor telemetry, mirrors each machine's state, detects anomalies, predicts remaining useful
life (RUL), explains its predictions, and adapts as operators give feedback.

The system is software-first: a Python simulator stands in for physical sensors, and real IoT
hardware replaces it later without changes downstream (same MQTT contract and message schema).

## 2. System context

```
┌───────────────────────────┐
│ Simulator (Built)         │  10 machines, physics model, 7 fault scenarios
│ later: real IoT gateways  │  publishes every N s (configurable)
└─────────────┬─────────────┘
              │ MQTT QoS 1   industrialtwin/{factory}/{machine}/telemetry
              │              industrialtwin/{factory}/simulator/{command,status}
              ▼
┌───────────────────────────┐
│ Eclipse Mosquitto (Built) │
└─────────────┬─────────────┘
              │ persistent session (queues QoS 1 while the API restarts)
              ▼
┌───────────────────────────────────────┐     ┌──────────────────────────────┐
│ API — FastAPI (Built)                 │────►│ PostgreSQL + TimescaleDB     │
│  MQTT ingest → validate → state →     │     │  machine_readings (hypertable)│
│  batch insert (dedup) → WebSocket     │     │  machine_states, assets, ... │
│  offline watchdog · simulator gateway │     └──────────────────────────────┘
│  REST /api/v1 · WS /api/v1/ws/live    │
└───────────────┬───────────────────────┘
                │ REST snapshot + WebSocket events
                ▼
┌──────────────────────────────┐        ┌───────────────────────────────┐
│ Web: 3D twin + dashboard     │        │ ML package (Planned, M4–M5)    │
│ Mobile companion (Built,     │        │ PyTorch · scikit-learn ·       │
│ health view only)            │        │ XGBoost · SHAP                 │
└──────────────────────────────┘        └───────────────────────────────┘
```

## 3. Repository layout

| Path | What | Status |
|---|---|---|
| `apps/web` | Next.js 16, React 19, Tailwind v4, shadcn/ui, Recharts, React Three Fiber | Built |
| `apps/mobile` | Expo SDK 58, Expo Router | Built (health view) |
| `services/api` | FastAPI, SQLAlchemy 2 (async), Alembic, aiomqtt, WebSockets | Built |
| `services/simulator` | asyncio MQTT simulator + `fleet.json` | Built |
| `libs/python/industrialtwin-common` | Shared MQTT service, topics, message + fleet schemas | Built |
| `ml` | Training/evaluation package | Planned |
| `infra` | Mosquitto config, Postgres init SQL, dev broker config | Built |
| `docker-compose.yml` | db, redis, mqtt, api-init, api, simulator, web | Built — e2e verified locally; also runs in CI |
| `scripts/e2e_smoke.sh` | Full-stack end-to-end test | Built |

**Why not npm workspaces?** Next.js and Expo pin different React/React Native toolchains;
hoisting them into one `node_modules` causes version conflicts. Each app owns its dependencies;
the root `package.json` is only a task runner.

**Why a shared Python library?** Topics, message schemas and the fleet file cross process
boundaries. Defining them once (`industrialtwin_common`) means the simulator, the API and future
hardware gateways cannot drift apart — a schema change breaks the build, not production.

## 4. Telemetry pipeline (milestone 2)

### 4.1 MQTT contract

| Topic | Direction | QoS | Retained | Payload schema |
|---|---|---|---|---|
| `industrialtwin/{factory_id}/{machine_id}/telemetry` | device → platform | 1 | no | `industrialtwin.telemetry.v1` |
| `industrialtwin/{factory_id}/simulator/command` | platform → simulator | 1 | no | `industrialtwin.simulator.command.v1` |
| `industrialtwin/{factory_id}/simulator/status` | simulator → platform | 1 | yes (+ last will) | `industrialtwin.simulator.status.v1` |

Identifiers are upper-case `[A-Z0-9_-]` (which also excludes MQTT wildcards); `factory_id` is
the site code and `machine_id` the asset tag. Telemetry payload:

```json
{
  "schema": "industrialtwin.telemetry.v1",
  "message_id": "uuid", "factory_id": "PLANT-A", "machine_id": "PMP-101",
  "timestamp": "2026-11-29T08:34:37.235Z", "seq": 23,
  "metrics": {"temperature_c": 66.1, "vibration_mm_s": 2.1, "pressure_bar": 7.30,
              "current_a": 75.7, "power_kw": 45.1, "rpm": 2950, "utilization_pct": 69.9},
  "sim": {"scenario": null, "health": 0.96}
}
```

`metrics.*` may be `null` (sensor reported nothing). `sim` is simulator ground truth, absent for
real hardware, and is stored so ML models can be evaluated against known faults.

### 4.2 Validation (rejected messages are counted and logged, never stored)

- Topic shape and identifiers; topic identity must equal payload identity.
- Strict schema: unknown fields rejected; timestamps must be timezone-aware (normalised to UTC)
  and at most 5 minutes in the future; values must be finite and physically plausible
  (e.g. −50…400 °C) — operating limits are a separate, per-machine concern.
- The machine must be registered (`register_fleet`); unknown devices are never auto-created.

### 4.3 Ingestion

`IngestService` (in `app/telemetry/ingest.py`) keeps the MQTT receive loop fast: it only
validates, evaluates state and enqueues. A writer task drains the queue in batches (up to 500
rows or 0.5 s), then in one transaction:

1. `INSERT … ON CONFLICT (asset_id, time) DO NOTHING RETURNING` — duplicates (QoS 1
   redelivery) are dropped by the primary key, including duplicates inside one batch.
2. Upserts `machine_states` for machines whose newest stored reading changed state.
3. After commit, broadcasts the stored readings to WebSocket subscribers.

Failed writes are retried three times, then counted as dropped. Late (out-of-order) readings
are stored but do not move a machine's current state.

### 4.4 Machine states

Evaluated per reading against limits stored on the machine's sensors (one sensor per metric,
created by `register_fleet` from `fleet.json`). Worst metric wins:

| State | Rule |
|---|---|
| CRITICAL | value at/beyond an alarm limit |
| WARNING | value at/beyond a warning limit, or a sensor sent no value |
| DEGRADED | within 25 % of the warning→alarm distance before the warning limit (scale-free) |
| NORMAL | otherwise |
| OFFLINE | no telemetry for `MACHINE_STALE_AFTER_S` (10 s) — set by a watchdog task |

Operating limits were calibrated from 3 simulated days of *healthy* running (warning ≈ healthy
p99.5 + margin), the way OEM limits are fixed — so machines that start in poor condition run
closer to them, and every scenario pushes every machine past at least a warning limit (tested).

### 4.5 Real-time delivery

`/api/v1/ws/live` streams JSON events: `hello`, `readings` (batched), `state`, `simulator`,
`heartbeat` (15 s). An in-process hub gives each client a bounded queue; a slow client drops
its oldest events instead of slowing ingestion. Clients load a REST snapshot first, then apply
events, and reconnect with exponential backoff.

*Scaling note:* the hub is per process. Running several API workers would need a shared bus
(e.g. Redis pub/sub) — not needed at this scale.

### 4.6 Simulator control

The API publishes a command with a `command_id` and waits (3 s) for a status message whose
`last_command` echoes it — so `200` means the simulator applied the command. `503` = broker or
simulator unavailable, `504` = no acknowledgement, `422` = the simulator refused it.

### 4.7 Reliability

- Both MQTT clients reconnect with exponential backoff + jitter and re-subscribe.
- The API uses a persistent MQTT session (fixed client id, `clean_session=false`): Mosquitto
  queues QoS 1 telemetry while the API restarts, and ingest de-duplicates any redelivery.
  Checked by `scripts/e2e_smoke.sh` (restarts the API mid-stream and checks for gaps — passed
  with Mosquitto, largest gap 1.0 s); not verifiable with `amqtt`, which drops anonymous sessions.
- The simulator's retained status plus a last-will message mark it offline if it dies.
- The API starts even if PostgreSQL or the broker are down; `/health` reports each dependency.

## 5. Backend (`services/api`)

```
app/
  main.py                create_app(): CORS, routers, TelemetryRuntime in lifespan
  core/config.py         pydantic-settings (env only)
  db/                    Base (naming convention), async engine + session factory
  models/                Site, Asset, Sensor, SensorReading, MachineReading, MachineStateRecord
  schemas/               Pydantic I/O models
  telemetry/             registry, state rules, ingest, hub, simulator gateway, queries, runtime
  api/v1/routes/         health, sites, assets, sensors, machines, dashboard, simulator, live
  scripts/               seed (M1 sample), register_fleet (fleet.json → DB)
migrations/              0001 assets & sensors · 0002 machine telemetry
```

**Endpoints** (under `/api/v1` unless noted)

| Method | Path | Behaviour |
|---|---|---|
| GET | `/healthz` (root) | Liveness only |
| GET | `/health` | PostgreSQL + Redis probes, MQTT connection state |
| GET, POST · GET, PATCH, DELETE | `/sites`, `/sites/{id}` | Site CRUD (M1) |
| GET, POST · GET, PATCH, DELETE | `/assets`, `/assets/{id}` | Asset CRUD (M1) |
| GET, POST · GET, PATCH, DELETE | `/sensors`, `/sensors/{id}` | Sensor CRUD incl. limits (M1) |
| GET | `/sensors/{id}/readings` | Per-sensor narrow readings (M1) |
| GET | `/sensors/latest` | Latest telemetry frame per reporting machine |
| GET | `/machines` | Machines with state, reasons and latest reading; filters `factory_id`, `machine_type`, `state` |
| GET | `/machines/{id}` | Detail incl. operating limits per metric |
| GET | `/machines/{id}/readings` | History `[start,end)` ≤ 7 days, raw or averaged with `bucket_s` (`date_bin`) |
| GET | `/machines/{id}/events` | Recent state changes and offline gaps (gap > `MACHINE_STALE_AFTER_S`), derived with window functions over stored readings; newest first (M3) |
| GET | `/dashboard/overview` | Fleet KPIs computed from stored states + latest readings, ingest counters |
| GET | `/simulator/status` | Last simulator status |
| POST | `/simulator/start`, `/stop`, `/configure` | Control (interval, time scale, enabled machines) |
| POST | `/simulator/machines/{machine_id}/scenario`, `/reset` | Inject / clear a fault scenario |
| WS | `/ws/live` | Live event stream |

Conventions: lists return `{items,total,limit,offset}`; tags upper-case; PATCH rejects unknown
fields; 404 / 409 / 422 as in milestone 1; deletes never cascade. Since M3, `latest` readings
and WebSocket `readings` items include `sim_health` (simulator ground truth, null for real
hardware).

## 6. Data model

```
sites 1 ──< assets 1 ──< sensors (limits)      sensor_readings  PK (sensor_id, time)
                  │
                  ├──< machine_readings  PK (asset_id, time)   wide: 7 metrics + state
                  ├──1 machine_states    PK asset_id           current state + reasons
                  ├──< machine_predictions  (asset_id, created_at)  model outputs over time
                  ├──< machine_anomalies    (asset_id, started_at)  anomaly episodes
                  ├──< drift_events         (asset_id, detected_at) drift detections
                  ├──< alerts ──> incidents ──< incident_events            (M7, RESTRICT)
                  └──< work_orders ──< work_order_events                   (M7, RESTRICT)
users ──< notifications;  users referenced by assignments, events and audit_log  (M7)
```

| Table | Kind | Status | Notes |
|---|---|---|---|
| `sites`, `assets`, `sensors` | relational | **Built** (M1) | sensors carry warn/alarm limits; types now include `power`, `utilization` |
| `sensor_readings` | hypertable | **Built** (M1) | narrow per-channel store for arbitrary hardware channels |
| `machine_readings` | hypertable | **Built** (M2) | one row per machine per frame; 1-day chunks, compression after 7 days (segment by `asset_id`); `id` = publisher message id; `state` at ingest; `sim_scenario`/`sim_health` ground truth |
| `machine_states` | relational | **Built** (M2) | upserted per batch; `reasons` JSONB |
| `minute_aggregates(asset, since, until)` | SQL function | **Built** (0005) | one row per complete UTC minute: last reading (model input), mean/min/max/std/rate of change per metric, `n_readings`; read by training and live inference alike |
| `readings_1m` | continuous aggregate | Planned | `minute_aggregates` computes on read; materialise only if volumes require it |
| retention policy | — | Planned | decide once data volumes are known |
| `machine_predictions` | relational | **Built** (M4) | one row per machine per prediction run: degradation, failure-risk score + level, RUL, confidence, forecasts (JSONB), `model_version`; cascades with the asset |
| `machine_anomalies` | relational | **Built** (M5) | one row per anomaly episode: peak severity, status, category, alert, SHAP contributions, residuals, reasons, guard/novelty snapshot |
| `drift_events` | relational | **Built** (M5) | PSI+KS feature / operating-profile drift and ADWIN changes; statistic, p-value, recommendation |
| model versions | filesystem | **Built** (M5) | `MODEL_DIR/registry.json` + bundle directories (no table needed) |
| `users` | relational | **Built** (M7) | people who can be assigned work (name, unique email, role, active); deactivated, never deleted |
| `alerts` | relational | **Built** (M7) | one row per alert; partial unique index `(asset_id, rule, dedup_key) WHERE status <> 'resolved'` = at most one open alert per condition; source type/id, evidence, `simulated`, first/last seen, `cleared_since`, occurrences |
| `incidents`, `incident_events` | relational | **Built** (M7) | identity `number` (INC-n), lifecycle timestamps, root cause/resolution; append-only event history |
| `work_orders`, `work_order_events` | relational | **Built** (M7) | identity `number` (WO-n), priority, status, due/scheduled/started/completed, `recommendation_key`, links to incident/alert/prediction; append-only history |
| `notifications` | relational | **Built** (M7) | in-app inbox per user; partial index on unread |
| `audit_log` | relational | **Built** (M7) | who (NULL = system) did what to which record, with `[old, new]` changes |

**Why both `machine_readings` (wide) and `sensor_readings` (narrow)?** A machine frame always
carries the same seven metrics, so a wide row is compact, inserts as one row and feeds ML
feature windows directly. The narrow table remains for hardware with arbitrary channels.

## 7. Frontend

**Web** — dark industrial design tokens in `apps/web/src/app/globals.css`.

- `/` overview: platform status, pump-skid preview, link to the twin, roadmap.
- `/twin`: the interactive 3D digital twin (section 8).
- `/machines/{id}`: one machine — live values, 30-minute trends for all seven metrics with
  limit lines, recent events, operating limits.
- `/monitoring`: six KPI cards (from `/dashboard/overview`, refetched at most every 2 s while
  events arrive), machine table with type/state filters, and six live single-metric charts for
  the selected machine with warning/alarm limit lines (10-minute history, then WebSocket points).
- `/simulator`: start/stop, interval and speed, per-machine enable, scenario injection with
  intensity, reset — every action confirmed by the simulator.

Charts follow the dataviz rules: one metric per chart (no dual axes), validated series colour
on the dark surface, a fixed status palette reserved for states and limit lines (always with an
icon or label), crosshair tooltips, gaps shown for missing data.

**Mobile** — field companion; currently shows live platform health.

## 8. 3D digital twin (milestone 3)

```
useFleet()  REST snapshot (machines, limits, KPIs) + /ws/live events; re-sync on reconnect
   │ machines[] (state, latest metrics, sim_health)
   ▼
TwinView ── FactoryScene (React Three Fiber, client-only, inside an error boundary)
   │          ├─ Building, Zones (static)
   │          ├─ TwinMachine × N  model + MachineLook (materials) + beacon + rings
   │          ├─ CameraControls (focus on selection, aspect-aware home view)
   │          └─ LabelProjector  ── writes screen positions into ──┐
   ├─ TwinLabels (DOM labels over the canvas)  ◄──────────────────┘
   ├─ MachinePanel (values, sparklines, /machines/{id}/events)
   └─ TwinLegend, mode selector, machine list, KPIs
```

**Mapping machines to 3D objects.** Every object is keyed by the backend asset id.
`layoutMachines()` (`lib/twin.ts`) places machines deterministically from `(id, machine_type)`
only: each type has a production zone; machines in a zone are sorted by `machine_id` and
spaced along it. Live readings therefore never move or recreate objects. The model comes
from `MODEL_BY_TYPE` by type; unknown types get a generic model in the "Unassigned bay".

**Synchronisation.** Each `TwinMachine` turns the latest backend data into *targets* — body
tint (by view mode), state colour, rotor speed from RPM, shake amplitude from vibration
relative to limits — in an effect. A per-frame loop eases the scene towards them
(`MachineLook.tick`), so changes are smooth (spin-up/run-down, colour fades) and a reading
never re-creates geometry or materials. Materials are owned per machine and disposed on
unmount; geometries are owned by R3F.

**States and colour.** State uses the fixed status palette (beacon, floor ring, label dot,
health view), never the data colour scale. Temperature and vibration views use a single-hue
sequential blue scale anchored to each machine's limits: the warning limit sits at 2/3 and the
alarm limit at 1 (`limitRatio()`), so machines with very different ranges read the same way;
offline machines and missing values show a neutral "no data" grey rather than stale colour.

**Labels.** Machine tags and zone names are ordinary DOM elements rendered by React over the
canvas; `LabelProjector` projects their 3D anchors each frame and writes the transform
directly (no React state per frame). This replaced drei's `<Html>`, whose per-label React
roots left the first label empty after a re-mount (found during verification). On narrow
canvases zone names hide and tags shrink to the machine number.

**Performance.** One canvas for the page; static scenery is drawn once; shadows come from a
single directional light; DPR is capped at 1.75; the label loop is O(labels) with no
allocations. Verified at 60 fps in the browser pane with live updates arriving.

**Adding a machine type:** backend `AssetType` (+ simulator if simulated) → a model in
`components/twin/models.tsx` (`MODEL_BY_TYPE`, including its spin axis) → `MODEL_HEIGHT` and a
zone in `ZONES` (`lib/twin.ts`).

## 9. Predictive maintenance (milestone 4)

Full methodology, results and limitations: [ml/README.md](../ml/README.md).

```
historian (simulator) ─MQTT─▶ API ingest ─▶ machine_readings ─▶ industrialtwin_ml.train
                                                    │                 │ bundle + metrics + model card
                                                    ▼                 ▼
                       PredictionService (every 60 s, worker thread) ◀── MODEL_DIR/LATEST
                                │
                    machine_predictions (history) ─▶ REST /predictions, /models/current
                                └──────────────────▶ WebSocket {"type": "predictions"}
```

- **Data:** the simulator's historian replays machine lives through MQTT, so training uses
  the same stored readings the live system writes. A life runs until failure (health ≤ 0.35)
  or until it is censored. Simulator ground truth is used **only** for labels.
- **Package:** `ml/industrialtwin_ml` is a separate package. It holds feature engineering,
  labels, the life-based temporal split, training/selection/evaluation and the `Predictor`.
  The API depends on it, and the same image runs the trainer (compose profile `ml`).
- **Tasks:** temperature and vibration forecasts (15/30/60 min), degradation, failure within
  24 h (a risk score with "elevated" and "high" thresholds), and RUL. Each task compares
  Random Forest, XGBoost and Gradient Boosting with baselines; selection never sees the test
  lives.
- **Serving:** the bundle is reloaded when `LATEST` changes. Inference runs in a thread pool;
  results are stored in `machine_predictions` (migration 0003) and broadcast in the same
  shape as the REST response.
- **No model is not an error:** endpoints return 503, and the UI says that no model is loaded.
- **Not built yet:** anomaly detection, SHAP explanations, and a self-learning loop
  (operator feedback → retraining → champion/challenger promotion) are planned (milestone 5+).

## 10. Anomaly intelligence and adaptive learning (milestone 5)

Full method, results and limitations: [ml/README.md](../ml/README.md).

```
same minute frame per machine (one SQL read per cycle)
        │
        ├─► Predictor.predict  (M4, unchanged)            ─► machine_predictions
        └─► Predictor.assess   (M5)                       ─► IntelligenceService
              normal-behaviour model per type                 ├─ episodes   ─► machine_anomalies
              (load-conditioned residuals → IF / MCD / AE)    ├─ ADWIN streams (forecast error,
              SHAP contributions, fault-pattern prototypes    │   anomaly score, sim-only concept)
              distribution guard on M4 features               ├─ PSI + KS every 15 min ─► drift_events
                                                              └─ WebSocket {"type": "anomalies"}
MODEL_DIR/<version>/ + LATEST (served) + registry.json (versions, gates, history)
        ▲ industrialtwin-train / industrialtwin-models candidate | promote | rollback
        └ API: GET /models, POST /models/{v}/promote, POST /models/rollback (gated, 409 otherwise)
```

- **One bundle.** The anomaly layer is fitted in the same training run, on the same life
  split, and stored in the same bundle (schema 4). Schema-3 (M4) bundles still load, and
  `assess` then returns nothing.
- **No duplicate service.** `PredictionService` reads each machine's minute frame once and
  runs both inference paths in a worker thread. `IntelligenceService` only consumes what the
  cycle produced. Monitoring failures are logged and never stop predictions.
- **Episodes, not rows.** Consecutive unusual assessments form one `machine_anomalies` row,
  holding the worst snapshot. It closes when behaviour returns to normal, after 10 minutes
  without assessments, or when the process restarts.
- **Promotion.** Candidates never change `LATEST`; promotion re-checks the stored gates.
  The API's `models` volume is writable for this reason. There is no authentication yet
  (M7), so these endpoints are for a local or trusted network only.

### 10.1 Sensor-frequency alignment (between milestones 5 and 6)

Raw readings stay in `machine_readings` as they arrive (about 1 Hz live, one per minute from
the historian). Everything model-facing reads **one** minute definition, the SQL function
`minute_aggregates` (migration 0005), with a pandas twin for data outside the database.

```
machine_readings (raw, kept) ──► minute_aggregates(asset, since, until)   complete UTC minutes only
                                   │
                                   ├─ <metric> = last reading of the minute ─► models (training and live)
                                   └─ <metric>__min/__max/__mean/__std/__roc, n_readings
                                         └─► high-frequency path (highfreq.py): within-minute range
                                             vs the machine's own robust baseline; raises severity,
                                             category "rapid_transient"; never changes predictions
```

- **Why the last reading.** It is one sample whatever the sampling rate, so a minute means
  the same thing in historian training data and in live data. A mean over ~59 readings is
  far quieter than one reading, which was the training/serving gap found in M5.
- **Alignment.** Minutes are `[t, t+60 s)` in UTC; the in-progress minute is never read and
  `since` is floored to its minute, so no partial minute is ever scored.
- **Compatibility.** Bundles record `config.input.aggregation_schema`; the predictor refuses
  a bundle built for a different schema. Older bundles have no key and are accepted, based
  on the evaluation in [ml/README.md](../ml/README.md#compatibility-of-the-existing-models).

## 11. Digital-twin simulation and optimisation (milestone 6)

**The twin model.** The simulator's physics (`MachineModel`) moved, unchanged, to
`industrialtwin_common.physics` so the simulator and the ML package share one model (checked
identical to the pre-move output with a one-off comparison against `main`; the simulator's
physics tests run unchanged). Three optional controls were added,
all `None` by default: `load_target`, `speed_setpoint` (VFD machines; no overspeed) and
`ambient_c`. The twin is that model with the machine's nameplate data from `fleet.json`
(mounted into the API as `FLEET_FILE`; without it the lab endpoints return 503).

**Honesty about what the twin is.** It is the same model that generates this project's
synthetic telemetry, so a what-if result says what that model predicts, not how a real
machine would respond. Every API response carries `simulated: true` and
`physical_control: "disabled"`; no simulation endpoint publishes MQTT or calls the simulator
gateway (a test makes the gateway fail if called).

```
ml/industrialtwin_ml/twin/
  whatif.py    operating points, validation, simulate() (minute rows, common random numbers)
  outcomes.py  energy, limits, health-stress index, failure-risk model outlook, deltas
  lab.py       what-if comparison of two points (series + summaries + deltas) for serving
  optimize.py  grid -> feasible -> Pareto front -> failure-risk model on finalists -> choice
  recommend.py actionable, explained recommendations (keep / change / constraint)
  control.py   RL task, safety shield, baselines, numpy policy, paired evaluation (numpy only)
  rl.py        Gymnasium env, SB3 PPO training, export to numpy (optional `rl` extra)
```

- **What-if:** both runs start from the same steady state and share the random seed, so
  their difference comes from the parameters. Optional abnormal condition (degradation,
  bearing wear, overheating, pressure drop, power surge) on the modified run or both.
- **Objectives** (minimised): mean power; health-stress index (1.0 = rated load; Montsinger
  10 °C rule and vibration²; ranks points, not a life prediction); energy per unit of output;
  downtime risk (alarm-limit proximity by default; the failure-risk model on sustained
  operation at the point is opt-in, because its scores on twin runs were volatile and
  disagreed with its live scores). When opted in, the model scores all finalists or none: if more than 5 % of any finalist's
  model inputs fall outside the model's training range, the optimiser uses alarm proximity
  for all of them and says so, because the model is extrapolating there (seen live: it gave
  1.00 to a normal point and 0.04 to an untrained speed/load combination). **Constraints:** meet the demand (checked against the analytic steady-state
  output) and stay inside every warning limit.
- **Decision variables follow the drive:** centrifugal machines on a VFD vary speed only
  (affinity law: flow ∝ speed, power ∝ speed³); fixed-speed machines vary load; other VFD
  machines vary load and speed. A change is recommended only if it differs from the current
  point and improves the weighted objective by ≥ 1 %, otherwise "keep".
- **RL:** an 8-hour shift with a random demand profile, one decision every 5 minutes. Reward
  = −(energy + 0.3·stress + 10·unmet demand + 2·warning time). Every controller (agent and
  baselines) acts through the same safety shield: clamp to the twin's ranges, rate limit
  (10 points per interval) and no increase once temperature or vibration is near its warning
  limit. PPO (SB3, tanh 64×64 MLP) trains offline (`rl-trainer`, profile `ml`); the actor is
  exported to `policy.npz` and run with numpy in the API, which therefore needs no PyTorch.
  Evaluation is paired: the same held-out demand profiles and noise for every controller,
  with 95 % intervals on the differences.
- **Storage:** migration 0006 `simulation_runs` (asset, kind what_if|optimization, name,
  parameters, result JSONB, failure-risk model version). Deleting a run deletes only the
  saved simulation.
- **API** (`/api/v1/simulations`): `GET machines/{id}/parameters`, `POST what-if`,
  `POST optimize`, `GET machines/{id}/recommendations`, `GET machines/{id}/rl`,
  `POST machines/{id}/rl/episode`, `GET/DELETE runs[/{id}]`. CPU-bound work runs in a worker
  thread.
- **Web:** `/simulation` (What-if, Optimisation, RL control, Saved runs; machine and tab in
  the URL), an optimisation-recommendations section on machine pages and a "Twin simulation"
  card in the 3D twin's machine panel linking into the lab.

## 12. Alerting, incidents and maintenance workflows (milestone 7)

```
 machine_states ─┐                       ┌─> alerts (one open per condition) ─> notifications (critical)
 predictions ────┼─> rules (pure) ─> reconcile ─┤
 anomaly episodes┘   conditions        (engine)  └─> audit_log
                                                     │
                        people ─> incidents ─> incident_events / work_orders ─> work_order_events
 predictions + anomalies ─> recommendations ─> work orders (one open per recommendation)
```

- **Rules** (`app/operations/rules.py`, pure, unit-tested) turn what milestones 2–5 already
  produce into *conditions*, each keyed by `(machine, rule, dedup_key)`: sensor limits via the
  machine state, offline, failure risk sustained over the last two predictions, wear/RUL from
  the latest prediction (≤ `3 × PREDICTION_INTERVAL_S`, min 5 min old), and one condition per
  open anomaly episode. An offline machine raises only the offline condition.
- **Engine** (`app/operations/engine.py`) runs every `ALERT_INTERVAL_S` in the API process:
  load facts → conditions → `reconcile` with the unresolved alerts (locked `FOR UPDATE`).
  New condition → new alert. Present condition → update the same alert (severity follows the
  condition; worse than acknowledged → active again; `peak_severity` kept). Absent condition →
  `cleared_since`, then resolved after `ALERT_CLEAR_HOLD_S`; a return within the hold counts
  another occurrence of the same alert. The partial unique index is the backstop: two
  concurrent evaluations cannot both insert the same open alert. Each run also sends due-date
  reminders for work orders due within `MAINTENANCE_NOTICE_H` (once per due date).
- **Incidents and work orders** (`app/operations/incidents.py`, routes): lifecycles in
  `lifecycle.py` (transition tables shared with the web app's buttons). Every status change,
  assignment, note and link writes an event (timeline) and an audit entry in the same
  transaction; notifications are created in that transaction and delivered after commit.
- **Recommendations** (`recommend.py`): wear/RUL, sustained high failure risk and known-fault
  anomaly episodes, each with a priority, due date and a stable key; a key with an open work
  order is not offered again and cannot be ordered twice (409).
- **Notifications** (`notify.py`): a `Channel` protocol; only `InAppChannel` exists (rows in
  `notifications` + a `notifications` WebSocket event naming the recipients).
  `NOTIFICATION_CHANNELS` is validated at startup, so a configured `email` fails loudly rather
  than silently doing nothing.
- **Acting user:** in milestone 7 an asserted `X-Acting-User` header. Since milestone 8,
  `ActorDep` (`app/api/actor.py`) is the signed-in user (section 13), and the routes were
  unchanged apart from their access checks.
- **History is preserved:** alerts, incidents and work orders `RESTRICT` deleting their
  machine; users are deactivated, never deleted.
- **Web:** `/operations` (summary, Alerts, Incidents, Machines), `/incidents/[id]`,
  `/maintenance`, `/maintenance/[id]`, a notification bell in the header, and an
  alerts/incidents/maintenance section on machine pages. Since M8, Team and the audit log live
  in `/settings`.

## 13. Organizations, sites and access control (milestone 8)

```
 organizations ─┬─ sites ─── assets ── sensors, readings, states, predictions, anomalies,
                │    │                  alerts, incidents, work orders (site via the asset)
                │    └── site_memberships ── users (role) ── auth_sessions, invitations
                └─ audit_log (organization + site, filled by trigger; append-only)
```

- **Tenancy.** An organization owns sites, and everything operational reaches its site through
  its asset. Users belong to one organization and have one role
  (`app/auth/permissions.py`: role → permissions; organization-wide vs per-site permissions;
  the ranks used for "manage only lower roles"). Memberships list the sites a non-admin may
  act on; organization admins reach all sites of their organization.
- **Sessions** (`app/auth/service.py`):
  - `secrets.token_urlsafe(32)`, stored as SHA-256 in `auth_sessions` with expiry, last-seen
    time and revocation.
  - Sent as the `itw_session` httpOnly SameSite=Lax cookie (Secure outside development), or
    as `Authorization: Bearer` for scripts. The token is returned in the body only when
    `issue_token` is set.
  - Passwords use `hashlib.scrypt` with per-user salts, constant-time comparison, and a dummy
    hash for unknown emails.
  - A per-email failure throttle answers 429.
  - Invitations are one-time tokens stored as hashes; issuing a new one revokes the old.
- **Request access** (`app/api/access.py`). `current_access` resolves the session into an
  `Access` holding the user, organization, reachable sites and whether this is the platform
  organization. It also refuses a cookie-authenticated unsafe method from a foreign `Origin`.
  Routes then use:
  - `access.require(permission, site_id)` → 403;
  - `access.site_filter(column)` / `site_scope()` for lists, applied before paging;
  - `scoped_asset()` / `scoped_record()` / `access.require_site()`, which answer 404 for
    records and sites the caller can't reach, so existence never leaks;
  - `access.require_writable()` → 409 for archived sites.
- **Platform controls.** The simulator, model registry and forced evaluation/prediction runs
  are deployment-wide, so `platform.control` holds only for admins of the platform
  organization (`PLATFORM_ORG_SLUG`).
- **Real time** (`app/telemetry/hub.py`, `routes/live.py`):
  - Each subscriber has an event filter; `publish` encodes per filtered subscriber, and an
    event is withheld if the filter fails.
  - `SiteView` maps factory codes and asset ids to the caller's non-archived sites.
  - `alerts` and `notifications` events carry no payload beyond "refetch", and only reach
    recipients.
  - The socket re-checks its session every 15 s and closes with 1008.
- **Notifications** go to active members of the alert's site in the same organization.
  Responders are operators, maintenance engineers and site managers; technicians are
  maintenance engineers.
- **Fleet overview** (`routes/fleet.py`):
  - one query per concern over the caller's sites: machine states, the latest prediction per
    machine (`DISTINCT ON`), and energy and utilisation from per-minute average power (kWh =
    Σ avg kW / 60);
  - also alert, incident and work-order counts within the range;
  - metrics without source data are returned in `unavailable` with a reason.
- **Audit** (`app/operations/audit.py`): every write adds a row in the same transaction.
  Triggers fill the site and organization from the entity when the writer didn't, and reject
  `UPDATE`/`DELETE`, so the log is append-only even against direct SQL.
- **Web** (`apps/web/src/components/auth/`):
  - `AuthProvider` loads `/auth/me`, redirects to `/login?next=` on 401 or a 1008 close, and
    keeps the header's site choice. The choice is added as `site_id` to scoped GETs (see
    `scopedPath` in `lib/api.ts`), and `SiteScoped` remounts views when it changes.
  - `can()` mirrors the server's rules for display only.
  - `RequirePermission` / `AccessDenied` show what is missing.
- **Migration 0008** keeps all data: one `default` organization, M7 roles mapped, existing
  users given every existing site, audit rows attributed. Tests run upgrade → downgrade →
  upgrade.

## 14. Analytics and energy intelligence (milestone 9)

```
machine_readings ──(RollupJob, 60 s, BRIN on received_at)──▶ machine_rollups (15-min sums)
                                                                  │
          scope.resolve (sites, range, granularity) ─▶ metrics.collect (one GROUP BY)
                                                                  │
        energy · operations · insights ─▶ recommendations (RecommendationJob, 15 min)
                 │                                   └─▶ work orders (M7) on accept
                 └─ optimization (M6 optimiser, simulated) · report · CSV
```

Formulas, thresholds and limitations: [ANALYTICS.md](ANALYTICS.md).

- **Rollups** (`app/analytics/rollup.py`, migration `0009`):
  - Raw readings are averaged per minute, then summed into 15-minute buckets of additive
    fields: reporting, running and state minutes, power and its minutes, peak 1-minute power,
    load, temperature, vibration, health, and simulated minutes.
  - Duplicates collapse on the readings primary key; mixed sampling rates count each minute
    once; gaps add nothing.
  - The refresh is incremental and idempotent. Readings received since the watermark mark
    their buckets for recomputation, so late data lands in the right bucket.
- **Scope** (`app/analytics/scope.py`): every endpoint (dashboard, CSV, report, optimisation)
  resolves its filters the same way:
  - machines within the caller's sites (404 otherwise);
  - range limits: ≤ 366 days, hourly ≤ 31 days;
  - periods in the site's time zone;
  - `site_scope()` gives background jobs the same per-site scope.
- **Metrics** (`app/analytics/metrics.py`):
  - One grouped query per request over the rollups, plus small indexed lookups: first reading
    per machine, incidents, work orders, predictions, anomalies.
  - `Agg` sums combine machines, sites and periods exactly, so averages are ratios of sums.
- **Insights** (`app/analytics/insights.py`): the range is compared with the preceding baseline:
  - load-normalised energy regression (`regr_slope`/`regr_intercept` in SQL);
  - availability, time outside limits, model degradation trend and anomaly episodes.
  - Open M7 alerts that already cover a condition are linked (`already_alerted`), not
    duplicated.
- **Recommendations** (`app/analytics/recommendations.py`, `analytics_recommendations`):
  - A partial unique index keeps one open recommendation per machine and condition.
  - Conditions handled by M7 alerts or predictive-maintenance work orders are skipped.
  - Accepting can open a work order (`recommendation_key = analytics:AR-n`); completing that
    order completes the recommendation.
  - Every change is audited.
- **Optimisation** (`app/analytics/optimization.py`):
  - Calls the Simulation Lab's `_context`/`_optimize` per machine (≤ 12), so the M6 optimiser
    is reused rather than copied.
  - Measured power is shown beside the result and kept separate from the simulated figures.
  - No simulator or machine commands are issued.
- **Web** (`apps/web/src/components/analytics/`):
  - `/analytics` has Energy, Operations, Insights & recommendations, and Optimisation tabs.
  - Filters live in the URL; the breadcrumb drills down organization → site → machine.
  - CSV downloads.
  - `/analytics/report` is a light print layout fed by `GET /analytics/report`.

## 15. AI Copilot (milestone 10)

```
/copilot · machine Diagnose · Ask Copilot buttons
        │ POST /copilot/conversations/{id}/messages {content, context}
        ▼
agent.answer ─▶ LLMProvider (Anthropic Messages API; none → grounded planner)
        │  tool_use                       ▲ tool_result (labelled untrusted data)
        ▼                                 │
run_tool ─ Pydantic args ─▶ InternalApi (in-process ASGI, caller's token) ─▶ existing /api/v1 routes
        │                                                        (role + site checks unchanged)
        ▼
copilot_messages (sources, tool calls, site_ids) · copilot_usage (tokens, latency, cost, errors)
```

Configuration, security model, evaluation and limitations: [COPILOT.md](COPILOT.md).

- **No new data access.** The 20 tools call the existing machine, prediction, anomaly, alert,
  incident, work-order, fleet, analytics and simulation endpoints in-process, using the
  caller's own session. Authorization is therefore the routes' own. There is no SQL and no
  write tool, and nothing is sent to machinery.
- **Agent loop** (`app/copilot/agent.py`):
  - the tool budget is `COPILOT_MAX_TOOL_CALLS`; after that, `tool_choice: none` forces an
    answer;
  - the whole loop is bounded by a timeout;
  - a grounding check flags record identifiers no tool returned;
  - provider errors, timeouts and an exhausted daily budget fall back to grounded mode.
- **Grounded mode** (`app/copilot/planner.py`): keyword intent → the same tools → rendered
  facts. It is used without a key and as the fallback.
- **Diagnosis** (`app/copilot/diagnosis.py`): facts, predictions and unavailable evidence are
  gathered with the same tools and kept apart. The model writes only the interpretation, and
  only when one is configured.
- **Data** (migration `0010`): `copilot_conversations` (owner-only), `copilot_messages`
  (content, sources, tool-call log, chart, sites used) and `copilot_usage` (one row per
  request). Rate limits and token budgets are counted from `copilot_usage`, so they hold
  across API processes.
- **Web** (`apps/web/src/components/copilot/`):
  - `/copilot` has three tabs: Ask (conversations, sources, charts, retry), Maintenance
    assistant (draft → confirm → work order) and Usage.
  - A diagnosis panel on machine pages.
  - Ask Copilot actions on the fleet, alert, incident and analytics pages.

## 16. Integrations (milestone 11)

Full design, configuration and limits: [INTEGRATIONS.md](INTEGRATIONS.md).

```
MQTT broker ─┐                                   ┌─▶ readings / states / alerts / analytics
OPC UA srv  ─┼─▶ Connector ─▶ IngestService.submit(org, site)
simulated   ─┘      │            (validation, dedup per machine+timestamp, per-source stats)
weather API ─▶ WeatherSource ─▶ environment_readings
                    │
          IntegrationManager (status, counters, events ─▶ integrations, integration_events)

events (alerts, incidents, work orders, states) ─▶ scan ─▶ webhook_deliveries (outbox)
                                                          └─▶ signed POST, retries, failed/disabled

external app ─ X-API-Key ─▶ /api/v1/public (scopes, sites, rate limit) ─▶ api_requests log
```

- **Connectors** (`app/integrations/connectors.py`) share one base: a supervised `run()` with
  exponential back-off and jitter, a status derived from last success and last error, counters
  and a bounded event list. MQTT reuses `industrialtwin_common.mqtt.MqttService` (now with TLS);
  OPC UA uses `asyncua`; the simulated connector labels its readings with simulation truth.
- **Ingest** (`app/telemetry/ingest.py`) gained a `source`, an organization and a site on
  `submit`, so a connector can feed only its own site's machines, and per-source counters that
  the health view reads.
- **Manager** (`app/integrations/manager.py`) reconciles running connectors with the database
  (start, restart on a configuration change, stop), persists their status every
  `INTEGRATION_STATUS_INTERVAL_S`, and is woken by API changes.
- **Secrets** (`app/integrations/secrets.py`): integrations store an `ITW_SECRET_*` variable
  name, never a value. Since M12, each organization is limited to its own `ITW_SECRET_<ORG>_`
  prefix. Webhook secrets are derived from `INTEGRATIONS_SECRET_KEY`.
- **Public API** (`app/api/v1/routes/public.py`, `app/integrations/api_keys.py`): API keys are
  SHA-256 hashed, scoped and site-limited; a middleware in `app/main.py` records every keyed
  request, which also feeds the per-key rate limit.
- **Webhooks** (`app/integrations/webhooks.py`): an outbox with a unique (endpoint, event key),
  claimed with `FOR UPDATE SKIP LOCKED`, so delivery is safe across processes and each event is
  sent once per endpoint. Targets are checked against private addresses before every send.
- **CSV** (`app/integrations/csv_io.py`): import plans (create / unchanged / conflict / error)
  and create-only commits; exports reuse the import columns.
- **Data** (migration `0011`): `integrations`, `integration_events`, `environment_readings`,
  `api_keys`, `api_requests`, `webhook_endpoints`, `webhook_deliveries`.
- **Web** (`apps/web/src/components/integrations/`): `/integrations` with Health, Connectors,
  API keys, Webhooks and Import & export tabs; site managers see Health and Connectors for
  their sites, read-only.

## 17. Production readiness (milestone 12)

- **Request context** (`app/core/observability.py`): a pure ASGI middleware, the outermost
  layer. It:
  - assigns or keeps `X-Request-ID` / `X-Correlation-ID`, held in ContextVars so every log line
    carries them;
  - adds security headers;
  - enforces `MAX_REQUEST_BYTES` (413);
  - records Prometheus metrics by route template;
  - writes the access log.

  A catch-all handler returns a generic 500 with the request ID.
- **Logging** (`app/core/logging.py`): one handler, text or JSON, with a redaction filter for
  keys, tokens and URL passwords.
- **Metrics:** a dedicated registry served at `/metrics`, protected by a token outside
  development. A collector reads runtime state at scrape time: workers, WebSockets, MQTT,
  ingest and the machine registry. ML inference and LLM calls are timed where they happen.
- **Workers** (`app/core/workers.py`): every background loop runs under `supervise()`, which
  restarts it with exponential backoff and tracks state, restarts, last error and the last
  successful cycle (`beat()`).
- **Readiness** (`app/core/readiness.py`): `/readyz` requires that the database answers, that
  `alembic_version` equals the heads shipped with the code, and that the workers have started.
- **Config guard** (`Settings.production_problems()`): in staging and production the API
  refuses to start with a wildcard CORS origin, an insecure cookie, private webhook or
  connector targets, and similar settings.
- **Database:** pool size, overflow, timeout and recycle settings, plus an optional
  `statement_timeout`.
- **Tenant isolation fixes:**
  - integration secrets are limited to `ITW_SECRET_<ORG>_` per organization;
  - connector targets are vetted against private networks;
  - webhooks are pinned to the vetted IP;
  - the API-key rate limit uses an advisory lock.

  Details are in [SECURITY.md](SECURITY.md).
- **Deployment:**
  - `deploy/docker-compose.prod.yml` adds Caddy as the only published service, an
    authenticated MQTT broker with ACLs, `no-new-privileges` and memory limits.
  - `scripts/deploy.sh` and the backup and restore scripts.
  - Further detail: [DEPLOYMENT.md](DEPLOYMENT.md), [OPERATIONS.md](OPERATIONS.md) and
    [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md).

## 18. Mobile app (milestone 13)

- **One backend.** `apps/mobile` (Expo SDK 58, Expo Router, TypeScript strict) uses the same
  REST API, WebSocket, sessions, roles and site scoping as the web app. Its only server-side
  additions are:
  - the `push_devices` table (migration `0012`);
  - `GET/POST /notifications/devices` and `POST /notifications/devices/unregister`;
  - a `push` notification channel.
- **Auth.** The login is `issue_token: true`, and the opaque session token is sent as a Bearer
  header. It is stored in the Keychain or Keystore through `expo-secure-store`. A 401 or the
  session expiry signs the user out and wipes the offline cache.
- **Data.** `useResource` shows the cached copy first, then the network result. It caches read
  responses per user for up to 7 days and labels stale data. Copies are dropped on 403/404.
  Writes are never queued offline.
- **Live.** The app connects to `/ws/live` with the Bearer header and reconnects with backoff.
  It reconnects on foreground and network changes, and after 45 s of silence. A 1008 close
  makes it re-check the session.
- **Push.**
  - `PushChannel` (`app/operations/push.py`) runs after commit, in a background task. It
    posts to the Expo push service, which relays to APNs/FCM.
  - Payloads carry generic lock-screen text and record ids only.
  - Dead tokens are disabled, and nothing is retried.
  - It is enabled with `NOTIFICATION_CHANNELS=in_app,push`.
- Details, setup and limitations: [MOBILE.md](MOBILE.md).

## 19. Security

- No secrets in code or compose files; `.env` is git-ignored; containers run as non-root users.
- CORS origins are an explicit allow-list.
- Since M8, every route except health needs a session, and access is enforced per role and
  site on the server and on the WebSocket (section 13,
  [ROLES_AND_PERMISSIONS.md](ROLES_AND_PERMISSIONS.md)).
- The Copilot acts only through the API as the signed-in user. Record text reaches the model
  as labelled, untrusted data, and the LLM key comes from `ANTHROPIC_API_KEY` only
  (section 15, [COPILOT.md](COPILOT.md#security)).
- The development broker accepts anonymous clients. The production compose file uses a
  password file and ACLs: a device may only publish under its own site's telemetry topic. TLS
  for devices is set up as described in [DEPLOYMENT.md](DEPLOYMENT.md).
- Milestone 12 review, fixes and open items: [SECURITY.md](SECURITY.md).
- The sign-in throttle and the live hub are per process: scaling the API out needs a shared
  store.

## 20. Roadmap

| Milestone | Scope |
|---|---|
| 0 — Foundation | ✅ Monorepo, apps booting, compose, CI, docs |
| 1 — Domain + storage | ✅ Site/asset/sensor models, migration 0001, CRUD + readings API |
| 2 — Telemetry | ✅ Simulator, MQTT ingestion, machine states, WebSocket stream, live dashboard, simulator control |
| 3 — 3D digital twin | ✅ Factory floor, 10 machine models, live state/speed/temperature/vibration, view modes, machine pages |
| 4 — Predictive maintenance | ✅ Historian, feature pipeline, forecasts/degradation/failure risk/RUL (RF/XGBoost/GB vs baselines), prediction API, AI Insights + twin integration (synthetic data) |
| 5 — Anomaly intelligence | ✅ Load-conditioned multivariate detection (IF, MCD, autoencoder), known/unseen/uncertain, SHAP, drift (PSI/KS/ADWIN), registry with gated promotion and rollback, Anomalies page + machine/twin integration (synthetic data) |
| 6 — Simulation & optimisation | ✅ What-if simulation on the twin, Simulation Lab, multi-objective optimisation, explained recommendations, RL control (PPO) vs conventional baselines; simulation only, physical control disabled |
| 7 — Alerting & maintenance workflows | ✅ Alert engine (dedup, escalation, auto-resolve), incidents, predictive maintenance work orders, in-app notifications, audit log, Operations/Maintenance pages |
| 8 — Fleet + access control | ✅ Organizations and sites, fleet overview, invitations and sessions, role- and site-based access on REST and WebSocket, append-only audit log, Settings |
| 9 — Analytics & energy intelligence | ✅ 15-minute rollups, energy/operations analytics with drill-down, baseline insights, recommendations linked to work orders, baseline-vs-optimised comparison (simulated), CSV and printable reports |
| 10 — AI Copilot | ✅ Grounded natural-language answers over 20 permission-checked tools, explainable diagnosis, maintenance assistant with confirmed work orders, NL charts, conversations, usage/cost tracking, eval dataset (no live model verified yet) |
| 11 — Integrations | ✅ MQTT/OPC UA/simulated connectors on the shared ingest path, weather sources, scoped public API with hashed keys and rate limits, signed webhooks via an outbox, CSV import/export, integration health and metrics (simulated external systems only) |
| 12 — Production readiness | ✅ Security review and fixes, structured logs, metrics, readiness, supervised workers, backups with a tested restore, hardened compose with HTTPS proxy, CI security scans, gated deploy workflow |
| 13 — Mobile app | ✅ Expo app for Android/iOS on the same API: secure sign-in, dashboard, live machines, alerts/incidents/work orders with role-gated actions, Copilot, inbox, offline read cache, push via Expo (device registration, lock-screen-safe payloads); no device or end-to-end push test yet |
| Next — External notifications | Email channel, invitation emails |
| 14 — Hardware | ESP32/gateway publisher on the same MQTT contract |
