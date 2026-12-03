# Milestone checklist

Each item is ticked only once it has been tested. "Verified locally" means it was run on the
development machine — first with local processes (Postgres.app 17 without TimescaleDB, `amqtt`
as the MQTT broker), then with the full Docker Compose stack (TimescaleDB, Mosquitto).

## Milestone 0 — Foundation ✅

- [x] Monorepo: web (Next.js), mobile (Expo), API (FastAPI)
- [x] Docker Compose, env templates, CI, README, architecture doc

## Milestone 1 — Asset & sensor data model ✅

- [x] Sites → assets → sensors → sensor readings, migration 0001, CRUD API, seed
- [x] TimescaleDB hypertable path verified in CI

## Milestone 2 — Real-time IoT simulation and monitoring ✅

### Simulator
- [x] 10 machines (2 each of pump, motor, compressor, fan, gearbox) with id, name, type,
      operating profile, initial health and operating limits — `services/simulator/fleet.json`
- [x] 7 metrics with correlated, physics-based behaviour (unit-tested: utilisation → power,
      current, temperature; speed → power by the affinity law; thermal lag; degradation)
- [x] Six required scenarios plus sensor disconnect; each pushes every machine past a warning
      limit (60 parametrised tests)
- [x] Configurable publish interval and time scale; machine selection; reset

### MQTT
- [x] Topic `industrialtwin/{factory_id}/{machine_id}/telemetry`, JSON, UTC timestamps
- [x] Reusable MQTT service (shared library): reconnect with backoff, logging, error handling
- [x] Payload validation (schema, plausibility, topic/payload identity, registered machines)
- [x] Verified locally: all 10 machines' messages observed on the broker by an independent client
- [x] Verified locally: broker restart → simulator and API reconnect automatically (2→4→8 s backoff)

### Storage
- [x] `machine_readings` (wide, hypertable when available) and `machine_states`, migration 0002
- [x] FKs, primary-key de-duplication, batch inserts, UTC timestamps
- [x] Verified locally: 270/270 messages stored, 0 rejected, 1 row per machine per second
- [x] Readings during an API restart are queued by the broker (persistent session) —
      verified with Docker + Mosquitto: API container restarted mid-stream, largest gap between
      stored readings 1.0 s (not verifiable with `amqtt`, which drops anonymous sessions)

### Backend
- [x] MQTT ingestion, state evaluation (normal/degraded/warning/critical/offline), offline watchdog
- [x] All required endpoints: `/machines`, `/machines/{id}`, `/machines/{id}/readings`,
      `/sensors/latest`, `/dashboard/overview`, `/simulator/status|start|stop|configure`, `/health`
- [x] WebSocket stream with heartbeat and clean disconnect handling
- [x] Integration test over a real (in-process) MQTT broker: publish → database → WebSocket hub,
      and the simulator command/acknowledge round trip

### Dashboard
- [x] KPI cards from the API (no hard-coded metrics)
- [x] Six live Recharts charts updating from WebSocket events (verified: series grew 61 → 65
      points in 4 s with no page interaction)
- [x] Machine table with type and state filters and machine selection
- [x] Simulator control panel: start/stop, speed, machine selection, scenarios, reset — every
      action confirmed by the simulator (verified in the browser)
- [x] Verified locally: API restart → dashboard shows "Reconnecting", then resumes live updates

### Live verification (this machine, Docker stack + branch API)
- [x] Trained on 200,266 stored readings (71 lives); the API loaded the bundle automatically
- [x] No fault active: all 10 machines "low" risk; degradation estimates within ±0.02 of ground truth
- [x] Injected degradation on PMP-101: the risk score rose 0.17 → 0.985 while the rule-based
  state stayed "normal". But the level stayed "low" (threshold 0.9967), degradation was
  underestimated (0.09 vs 0.25) and confidence stayed "high". The fault is far faster than
  the training lives. Recorded as a limitation; not fixed.
- [x] AI Insights, machine page and twin "Failure risk" view checked in the browser

### Docker & CI
- [x] Compose: db, redis, mqtt (health-checked), api-init (migrations + fleet), api, simulator, web
- [x] `scripts/e2e_smoke.sh` passes locally against the full stack: all services healthy,
      fleet registered, telemetry stored for all 10 machines, scenario → state change, reset,
      API restart without data loss, web served
- [x] Production web image verified in the browser: live updates, no console errors
- [ ] e2e job passing in GitHub Actions — pending (branch not pushed yet)

### Known limitations
- No authentication on REST, WebSocket or MQTT (milestone 7).
- WebSocket fan-out is per API process (multi-worker would need Redis pub/sub).
- The mobile app shows platform health only; live machine views are not built yet.
- The 3D twin is not yet driven by telemetry (milestone 5).

## Milestone 3 — Interactive 3D digital twin ✅

Verified in the browser against the full Docker stack (TimescaleDB, Mosquitto, API,
simulator) with a production build of the web app.

### Scene
- [x] Factory floor with five production zones, walls, columns, pipe rack, cable tray, floor
      markings, lighting and shadows
- [x] Recognisable procedural models for all five types (pump, motor, compressor, fan,
      gearbox); no external assets
- [x] All 10 machines rendered; every 3D object's backend id matched the API's (10/10)
- [x] Camera rotate / zoom / pan, smooth focus on selection, reset; wheel zoom does not scroll
      the page; aspect-aware home view (all 10 machines in view at 375 px wide, no label overlap)

### Interaction
- [x] Select by clicking the 3D model, its label, or the machine list; selection ring;
      clicking empty floor clears
- [x] Panel: name, id, type, state + reason, all 7 metrics, last update, simulator health,
      sparklines, recent events (24 h), link to `/machines/{id}`
- [x] Machine page `/machines/{id}`: live values, 7 trend charts with limits, events, limits table

### Live synchronisation (no client-side data)
- [x] Pressure drop on CMP-301: twin went normal → degraded (3.5 s) → warning (5.5 s) →
      critical (10.6 s) with no page interaction; panel and KPIs updated
- [x] Communication failure on FAN-402: shown offline (grey) at 10.8 s
- [x] Overheating on PMP-102 at 600x: temperature 69.7 → 127 °C, temperature-view tint moved
      to the top of the scale, state critical
- [x] API container restart: Live → Reconnecting (4.2 s) → Live (13.6 s), snapshot re-synced,
      all labels intact
- [x] Smooth transitions (colour easing, rotor spin-up/run-down, shake), rotor speed from RPM

### Visual health system
- [x] Status colours (green / amber / orange / red / grey) on beacon, ring, label; legend with
      counts
- [x] View modes Normal / Temperature / Vibration / Machine health; temperature and vibration
      mapped relative to each machine's limits; legend shows the selected machine's warning and
      alarm values

### Engineering
- [x] `GET /machines/{id}/events` and `sim_health` in latest readings, with tests (API: 70 tests)
- [x] Unit tests for layout/mapping, colour scale, tint per mode, motion, home view (web: 27 tests)
- [x] No console errors in production or development builds; 60 fps with live updates;
      canvas not recreated
- [ ] Renderer geometry/texture counts were not measured (not reachable from the page)
- [x] CI for this branch (PR #3, all six checks green)

### Known limitations
- "Recent events" are rule-based (state changes, reporting gaps); ML anomaly detection is M5.
- Machine health is simulator ground truth; M4 adds a model estimate next to it.

## Milestone 4 — AI-powered predictive maintenance

**All training and evaluation data is synthetic** (simulated run-to-failure lives). The metrics
show the pipeline works on that data; they are not evidence of accuracy on real equipment.
Details: [ml/README.md](../ml/README.md).

### Data
- [x] Historian replays seeded machine lives (degradation / bearing wear / healthy, failure at
  health 0.35, maintenance gaps) through the real MQTT → API → PostgreSQL path
- [x] Training reads `machine_readings` from PostgreSQL. Simulator ground truth is used only for labels.
- [x] Lives recovered from stored data by reporting gaps (≥ 45 min)
- [x] DB-backed test of the training loader against the API schema

### Data preparation
- [x] Per-minute resampling; short gaps (≤ 5 min) bridged, longer gaps stay missing
- [x] Normalisation by each machine's own operating limits; missing limits stay missing
- [x] Backward-only rolling features (15 min, 60 min, up to 6 h trend), type one-hots
- [x] Feature validation (schema, numeric, finite, plausible range)
- [x] Leakage tests: no look-ahead, no ground truth or state in features, folds never split a life
- [x] Reproducible: seeded generation and training, deterministic split, data fingerprint in the bundle

### Models and evaluation
- [x] Random Forest, XGBoost, Gradient Boosting, each in its own pipeline
- [x] Tasks: temperature and vibration forecasts (15/30/60 min), degradation, failure within 24 h, RUL
- [x] Temporal split by whole life; selection on validation (regression) or life-grouped CV
  (failure risk); test lives never used for selection
- [x] MAE / RMSE / R² and precision / recall / F1 / ROC-AUC / PR-AUC against baselines (mean,
  ridge, persistence, base rate, logistic)
- [x] Bundle + `metrics.json` + `MODEL_CARD.md` per training run (synthetic-data statement included)

### API
- [x] `machine_predictions` table (migration 0003, round-trip tested)
- [x] Prediction service: periodic, off the event loop, stored and broadcast on the WebSocket
- [x] `GET /models/current`, `POST /predictions/run`, `GET /predictions/latest`,
  `GET /machines/{id}/predictions`, `/health`, `/failure-risk`; 503 without a model

### Dashboard
- [x] AI Insights page: fleet risk table, measured vs forecast charts with 80% band, model
  performance tables with baselines, synthetic-data notice
- [x] Machine page: AI predictions section
- [x] 3D twin: "Failure risk" view mode, risk flags on labels and the machine list, model
  health estimate next to the ground truth

### Docker & CI
- [x] API image installs the ML package (with `libgomp1` for XGBoost); verified by building it
- [x] Compose profile `ml`: `historian` and `trainer` one-shot services; shared `models` volume
- [x] CI: ML job (lint, types, tests); API job installs `ml/`; e2e runs historian + trainer
- [x] CI for this branch (PR #4, all seven checks green)

### Known limitations
- Synthetic data only. Degradation is easy on this simulator (R² ≈ 0.99); expect far less on real machines.
- Few failing test lives, so failure-risk and RUL metrics have wide, unreported uncertainty.
- Failure-risk outputs are ranking scores, not calibrated probabilities.
- RUL is the weakest task; the logistic baseline is competitive on failure risk.
- Faults much faster than the training lives are detected late, and confidence doesn't flag them.
- No anomaly detection, explanations (SHAP) or retraining loop yet (M5+).

## Milestone 5 — Anomaly detection and adaptive model learning

**Synthetic data only**, as in M4. Details and numbers: [ml/README.md](../ml/README.md).

### Investigation of the M4 fast fault
- [x] Replayed the stored PMP-101 window. The fault was ~3x faster than any training life;
  the per-feature confidence check was blind (0–3 of ~150 features out of range); the
  sensors trailed health. Both limited observability and undetected unusualness contributed.
- [x] A trend-speed guard was tested and rejected: it did not separate the fault and caused false alarms.

### Anomaly detection
- [x] Load-conditioned multivariate detectors per machine type: Isolation Forest, MCD
  Mahalanobis and autoencoder, with a 2-of-3 vote and thresholds from held-out normal data
- [x] Categories: vibration, thermal, pressure, power, combined mechanical + electrical
- [x] SHAP sensor contributions, presented as association rather than cause
- [x] Evaluated per fault against the limit-rule baseline (real simulator history: ensemble
  12/13 episodes at a 3.5 min median delay; baseline 11/13 at 7.5 min; 2.0 % false alarms)

### Known / unseen / uncertain
- [x] Fault-pattern prototypes (directions, several per fault, including stable wear)
- [x] Distribution guard on the M4 feature space; prediction scores are never changed
- [x] Leave-one-fault-out evaluation of "unseen"

### Drift
- [x] PSI and KS drift on load-conditioned residuals and per-machine operating profile, against each
  machine's normal training operation (fleet-pooled and all-rows references were tried and rejected)
- [x] ADWIN on forecast error, anomaly score and (simulation-only) concept drift

### Adaptive learning
- [x] Registry over `MODEL_DIR` (adopts the M4 `LATEST`), version history, candidates
- [x] New-data validation; champion/challenger on lives neither model saw; predefined gates
- [x] Gated promotion (CLI and API, 409 otherwise) and rollback; training never auto-deploys
- [x] Real-data check: an M5 candidate against the adopted M4 champion was rejected for lack of
  new evidence (0 lives unseen by both); its promotion was refused and `LATEST` was unchanged

### API and dashboard
- [x] Migration 0004 (`machine_anomalies`, `drift_events`), round-trip and `alembic check`
- [x] Endpoints: `/anomalies`, `/anomalies/latest`, `/anomalies/summary`,
  `/machines/{id}/anomalies`, `/drift/events`, `/models`, `/models/{v}/promote`, `/models/rollback`
- [x] Anomalies page, machine-page section, twin "Anomalies" view and alert flags, checked in the
  browser against the live Docker stack with the real-data bundle
- [x] Fixed an M3 bug found during this check: the twin's WebGL probe created a new context on every
  render (via `useSyncExternalStore`), so with live updates the browser evicted the 3D scene's
  own context. The probe now runs once and frees its context; the scene stays alive under live data.

### Tests
- [x] ML: detection, multivariate (load-conditioned) case, known and unseen faults, fast
  fault (detected as a known pattern), missing data, false positives, PSI/KS/ADWIN, concept drift, registry, champion/challenger, M4 bundles
- [x] API: episodes, ADWIN streams, PSI/KS check in a real cycle, registry endpoints; all M4 tests unchanged
- [x] Web: helpers and twin tint
- [ ] CI for this branch — pending (not pushed yet)

### Finding: a gap between training and serving data
- The drift monitor flagged major residual drift on 6 of 10 machines. Cause confirmed: training
  history comes from the historian at **1 reading per minute**, while live data averages
  **58.8 per minute**. Live minute means are about 9x less noisy (FAN-402 vibration residual sd
  0.0011 vs 0.0101) and slightly offset. This affects M4's noise features too. Not fixed in M5:
  the historian should emit the live sampling rate, or live data should be resampled to match
  training (a pipeline decision).

### Known limitations
- 2.0 % per-minute false alarms; similar faults (bearing wear vs degradation) can't be told
  apart as "unseen"; worn gearboxes raise false "unseen" alerts (cause not established); the
  fast fault is caught ~22 min in as a known pattern, not flagged as out of distribution.

## Between milestones 5 and 6 — engineering decisions

### Decision 1: sensor-frequency alignment (hybrid architecture)
- Raw readings stay in `machine_readings` untouched. One minute definition, SQL function
  `minute_aggregates` (migration 0005) with a pandas twin, serves training and live inference.
- Per metric and complete UTC minute: last reading (the model input), mean, min, max, sample
  std and within-minute rate of change, plus `n_readings`. The in-progress minute is never
  read; `since` is floored, so no partial minute is scored.
- Models keep one value per minute: the last reading means the same at 1 reading/min
  (historian) and ~60/min (live). This removes the M5 training/serving gap.
- High-frequency path (`highfreq.py`): each sensor's within-minute range is compared with the
  machine's own robust baseline. A rapid transient raises severity and is reported as
  `rapid_transient` even when the minute-level models see nothing; predictions are unchanged.
- Bundles record `aggregation_schema`; mismatched bundles are refused. The historian gained
  `--step-s` so future training history can be sub-minute.
- Compatibility evaluated before any retraining: training inputs identical (845,196 of 845,196
  minutes); on healthy live minutes out-of-range M4 features fell 5.9 % → 2.0 % and M5
  anomaly flags (health ≥ 0.9) 13.4 % → 2.8 % (training 1.6 %). No model retrained. Details
  and caveats: [ml/README.md](../ml/README.md#compatibility-of-the-existing-models).
- Tests: 25 ML tests (statistics, half-open UTC buckets, complete minutes only, leakage,
  train/serve equality, sampling-rate skew, rapid dip caught, 10 quiet seeds, inactive on
  historian data, earlier transient not masking a new one) and 3 database tests (schema,
  SQL = pandas, inference reads complete minutes only).

### Decision 2: stale drift records (local development database only)
- 74 `drift_events` rows from scratch bundle `20261129T133349Z` (the rejected fleet-pooled
  drift design, 2026-11-29 13:39 UTC) were identified by model version and details shape.
- Verified before deleting: no foreign keys or rows reference them; the bundle is in no model
  registry. Backed up (CSV + JSONL + checksums, git-ignored, with a restore command), then
  deleted by exact id in one transaction that required exactly 74 rows.
- Final state: 6 drift events, all current design (`details.reference`), from
  `20261129T135513Z`. Anomaly episodes (10) and predictions (936) were left untouched.

### Also fixed
- `test_adwin_streams_raise_drift_events` used a fixed date that fell outside the API's
  30-day window from 2026-12-01; it now uses a date relative to today.
- Anomaly training crashed when a machine type's validation life held no normal minutes
  (seen in the CI end-to-end run, where not every historian reading is stored before training,
  so a gap can split off a worn fragment as the validation life). Such types are now skipped,
  like types with too little training data. Regression test added. CI E2E runs fit different
  machine types from run to run for the same reason (PR #5 loaded 34,945 of 35,974 readings).


## Milestone 6 — Digital-twin simulation and optimisation ✅ (simulation only)

Everything here runs on the twin, which is the simulator's own physics model. Physical machine
control is disabled; no simulation endpoint publishes MQTT or calls the simulator gateway (a
test makes the gateway raise if it is called). Details: [ml/README.md](../ml/README.md#milestone-6--digital-twin-simulation-and-optimisation).

### Twin and what-if
- [x] Physics moved unchanged to `industrialtwin_common.physics` (one-off output comparison
  against `main` at the move; the simulator's physics tests run unchanged). Optional load target, VFD speed setpoint and
  ambient controls (all off by default).
- [x] What-if of current vs modified point with common random numbers; temperature,
  vibration, pressure, RPM and power series; abnormal conditions; failure-risk model outlook.

### Optimisation and recommendations
- [x] Four objectives (energy, health stress, energy per output, downtime risk), demand and
  warning-limit constraints, Pareto front, weighted choice, "keep" when the gain is < 1 %.
- [x] Recommendations with actions, reasons (including objectives that get worse), expected
  values and the source of the risk estimate; all marked simulated.
- [x] Downtime risk is alarm-limit proximity by default. The failure-risk model is opt-in
  (its twin scores disagreed with its live scores, e.g. CMP-301 0.98 vs 0.09) and is not used
  where it would extrapolate (> 5 % of inputs outside its training range).

### Reinforcement learning
- [x] Gymnasium environment (passes `check_env`), safety shield for every controller,
  demand-following and nominal baselines, PPO (Stable-Baselines3), numpy export so the API
  needs no PyTorch; a test checks the numpy policy matches SB3's deterministic actions.
- [x] Paired evaluation on 20 held-out shifts with 95 % intervals. Results below.

| Machine | Levers | Train s | Energy kWh (RL / DF / nominal) | Demand served % (RL / DF / nominal) | Stress (RL / DF / nominal) | Warning min (RL / DF / nominal) |
|---|---|---|---|---|---|---|
| CMP-302 | load, speed | 275.6 | 196.6 / 200.3 / 182.2 | 97.0 / 95.0 / 82.1 | 0.308 / 0.646 / 0.527 | 1.4 / 40.1 / 0.0 |
| MTR-202 | load, speed | 306.4 | 372.3 / 367.0 / 428.3 | 99.3 / 97.1 / 95.6 | 0.195 / 0.367 / 0.448 | 0.0 / 1.0 / 0.0 |
| PMP-101 | speed | 170.9 | 60.7 / 58.1 / 88.2 | 98.1 / 99.9 / 99.9 | 0.297 / 0.287 / 0.495 | 0.0 / 0.0 / 0.0 |
| GBX-501 | load | 133.9 | 115.1 / 102.0 / 126.1 | 99.7 / 96.9 / 99.1 | 0.768 / 0.717 / 0.815 | 0.0 / 0.0 / 0.0 |

| Machine | Energy kWh: RL − DF (95 % CI) | Demand served %: RL − DF (95 % CI) | Stress: RL − DF (95 % CI) | Warning min: RL − DF (95 % CI) |
|---|---|---|---|---|
| CMP-302 | −3.7 [−6.4, −1.0] | +2.0 [1.4, 2.6] | −0.338 [−0.353, −0.323] | −38.8 [−51.4, −26.1] |
| MTR-202 | +5.3 [2.3, 8.4] | +2.2 [1.9, 2.5] | −0.172 [−0.177, −0.166] | −1.0 [−3.0, 1.0] |
| PMP-101 | +2.5 [1.2, 3.8] | −1.8 [−2.1, −1.6] | +0.010 [0.001, 0.019] | +0.0 [0.0, 0.0] |
| GBX-501 | +13.1 [12.7, 13.5] | +2.8 [2.6, 3.0] | +0.051 [0.050, 0.052] | +0.0 [0.0, 0.0] |

Per shift, mean over 20 held-out shifts; DF = demand-following. 150,000 PPO steps per machine,
one training seed; training times are wall-clock in Docker on a laptop CPU with the dev stack running.

What the numbers say:
- **CMP-302 (load and speed):** RL used less energy than demand-following (−3.7 kWh per shift),
  met more demand (+2.0 points) and spent 38.8 fewer minutes beyond a warning limit. Nominal
  used less energy still, but met only 82 % of demand.
- **MTR-202 (load and speed):** RL met more demand (+2.2 points) with lower stress, but used
  more energy than demand-following (+5.3 kWh).
- **PMP-101 (VFD speed only):** RL is worse than demand-following on energy (+2.5 kWh) and on
  demand served (−1.8 points). A plausible reason, not tested: for an affinity-law pump,
  following demand on the speed curve is already close to optimal.
- **GBX-501 (load only):** RL met more demand (+2.8 points) but used 13 % more energy and ran
  with slightly higher stress.

So the agent is not better than a well-designed conventional controller in general: it wins
clearly on one machine, trades energy for served demand on two, and loses on one.

### API, storage and web
- [x] `/api/v1/simulations`: parameters, what-if, optimise, recommendations, RL report and
  episode, saved runs (list/get/delete). Migration 0006 `simulation_runs`, verified
  upgrade → downgrade → upgrade.
- [x] `/simulation` Simulation Lab (What-if, Optimisation, RL control, Saved runs), a
  recommendations section on machine pages, and a "Twin simulation" card in the 3D twin.
- [x] `rl-trainer` compose service (profile `ml`); E2E smoke covers parameters, what-if,
  recommendations, a short RL training run and the episode endpoint.

### Found and fixed during live verification
- Fixed-speed machines were described as "speed on drive curve"; now load only.
- The what-if baseline was re-read at run time and could drift from the point on screen;
  the UI now sends the displayed point. Same fix for the optimiser, where a drifted current
  point produced a false "current point breaks a constraint".
- `0.55 * 100` is `55.00000000000001` in floating point, so the slider's minimum speed was
  rejected (422). The range is now exact; regression test added.
- The failure-risk model reported "downtime risk 94.6 % lower" for an untrained speed/load
  combination. Fixed by the extrapolation rule and by making the model opt-in.

### Known limitations
- The twin generated the training data, so nothing here is evidence about a real machine.
- The health-stress index ranks operating points; it is not a calibrated life model.
- One RL training seed per machine; demand assumed observed and controls exact.

## Milestone 7 — Intelligent alerting, incidents and predictive maintenance workflows ✅ (in-app notifications only)

Builds on the existing machine states, predictions and anomaly episodes; nothing from earlier
milestones was replaced. There is still no authentication: the person a browser "acts as" is
sent in an `X-Acting-User` header that is asserted, not verified (milestone 8 replaces it).

### Alerts
- [x] Rules for sensor limits (via machine state), offline machines, failure risk sustained
  over two predictions, wear / remaining life, and open anomaly episodes; severities
  info / warning / high / critical; each alert has machine, timestamps, description and
  recommended action. Unit-tested per rule.
- [x] No duplicates for an ongoing issue: the engine updates the open alert for a condition,
  and a partial unique index rejects a second open alert for it (tested directly against
  PostgreSQL).
- [x] Status follows the condition: escalation re-activates an acknowledged alert and keeps
  `peak_severity`; a cleared condition resolves the alert after a 60 s hold; a return within
  the hold is the same alert (occurrences + 1); after resolution a new alert is raised.
- [x] Each alert links to its origin (machine-page section for the state, prediction or
  anomaly episode; the episode id is kept) and says whether it was raised from simulated
  telemetry.

### Incidents
- [x] Created from an alert (or several on one machine) or by hand; open → acknowledged →
  investigating → resolved (resolution required) → closed; reopen from resolved; invalid
  transitions return 409 with the allowed targets.
- [x] Assignment (active users only), notes, linked alerts and work orders, full timeline;
  time to acknowledge, time to resolve and open duration.

### Predictive maintenance
- [x] Recommendations from wear/RUL, sustained high failure risk and known-fault anomaly
  episodes, with priority and due date; one open work order per recommendation (409 on a
  second).
- [x] Work orders: create (from a recommendation, an incident or by hand), assign, schedule
  (date required), start, complete (notes required), cancel; history per work order and per
  machine; due-date reminders to the assignee (or all technicians) once per due date.

### Notifications and audit
- [x] In-app notifications for critical alerts, high/critical incidents, assignments, status
  changes and maintenance due/overdue; unread counts, mark one / all read; 403 for someone
  else's notification.
- [x] Channel interface for email/push; only `in_app` exists and an unknown configured
  channel fails at startup. **Email and push are not implemented.**
- [x] Audit log for alert, incident, work-order and user changes (system actions have no
  actor).

### API, storage and web
- [x] Migration 0007 (users, alerts, incidents, incident_events, work_orders,
  work_order_events, notifications, audit_log); verified upgrade → downgrade 0006 → upgrade,
  and `alembic check` reports no drift. Machines with operational history can't be deleted.
- [x] Endpoints with validation, pagination, filtering, search and sorting — see
  [services/api/README.md](../services/api/README.md#operations-api-milestone-7).
- [x] Web: `/operations` (summary, Alerts, Incidents, Machines, Team, Audit log),
  `/incidents/[id]`, `/maintenance`, `/maintenance/[id]`, notification bell and "Acting as"
  selector in the header, alerts/incidents/maintenance section on machine pages.

### Tests
- API: 30 unit tests (rules, reconcile, lifecycles, recommendations, channels) and 10
  database tests (alert generation, dedup, escalation, auto-resolve, the unique index, incident
  lifecycle, invalid transitions, assignment, work orders, reminders, notifications, users,
  summary, machine history, filters, pagination, 404/409/422 cases). Full API suite: 132
  passed, 1 skipped (TimescaleDB hypertable test; Postgres.app has no TimescaleDB).
- ML suite unchanged: 113 passed. Web: 57 Vitest tests passed (10 new), `tsc` and ESLint clean.
- `scripts/e2e_smoke.sh` gained an operations step (engine run, incident lifecycle including a
  rejected transition, work order to completion, in-app notification, machine timeline).

### Live verification (Docker stack, simulated telemetry)
- The engine raised alerts on its own from the running simulator: end-of-life (wear / RUL)
  critical on CMP-302 and FAN-401, failure risk high on CMP-302. All were marked simulated.
- In the browser, at phone width (293 px pane): added an engineer and a technician, acknowledged
  an alert, opened INC-1 from it with an assignee, moved it to Investigating, created WO-1 from
  the incident, then scheduled, started and completed WO-1 with notes. The incident was then
  resolved and closed through the API: resolving without a resolution was rejected (409).
- The assignee received 8 in-app notifications (assignments and every status change), and the
  header bell showed "8 unread" when acting as them. The audit log recorded each change, and the
  machine page's operations section showed the merged timeline. No console errors.
- Found and fixed: timelines showed raw statuses ("in_progress"); they now read "In progress".
- Found and fixed: the Docker database stayed on migration 0006 because the `api-init` image
  was not rebuilt; the README now says to build it too.

### Known limitations
- No authentication or authorisation: anyone who can reach the API can act as anyone.
- Notifications are in-app only.
- Alert thresholds for wear, RUL and failure risk rest on models trained on simulated data.
- The engine runs inside the API process; with several API replicas each would evaluate
  (the unique index keeps that safe, but it is wasted work).

## Milestone 8 — Multi-site fleet management and role-based access control ✅

Builds on milestone 7. Sign-in sessions replace the asserted `X-Acting-User` header (removed).
Everything else is kept: the existing site, machines, telemetry, alerts, incidents, work orders
and audit history move into one organization through migration `0008`. Full rules:
[ROLES_AND_PERMISSIONS.md](ROLES_AND_PERMISSIONS.md).

### Organizations and sites
- [x] `organizations` own sites; machines, sensors, alerts, incidents, work orders,
  notifications and audit records belong to a site through their machine.
- [x] Site create, edit, view, archive and restore, plus delete for a site with no machines.
  Archived sites are read-only (409 on changes) and leave the live stream, but their history
  stays visible.
- [x] Site selector in the header. Every site-scoped list and dashboard follows it, and the
  choice is remembered per browser.
- [x] **Fleet overview** (`/fleet`, `GET /fleet/overview`), all from recorded data:
  - totals, machines by state, active and critical alerts, open incidents, pending and
    overdue work orders;
  - per site: mean and lowest health, highest failure risk and the riskiest machine;
  - energy (kWh, integrated from the 1-minute power history), utilisation, telemetry
    coverage, and alerts, incidents and completed work orders within the range;
  - a risk ranking;
  - filters for site, machine type, health state, date range (24 h default, at most 31 days)
    and archived sites.
- [x] **Not invented:** OEE and energy cost are listed as *unavailable*, with the reason
  (no production counts or quality data; no tariff). Every site says whether its data is
  simulated.

### People and access
- [x] Five roles: Organization admin, Site manager, Maintenance engineer, Operator and
  Viewer. Each user also has site memberships.
- [x] Invitations by one-time link (72 h, single use; reissue invalidates the old link),
  activation on acceptance, deactivation that ends sessions at once, and reactivation. People
  are never deleted.
- [x] Sessions:
  - 256-bit opaque tokens, stored as SHA-256 hashes;
  - an httpOnly SameSite=Lax cookie for the browser, or `Authorization: Bearer` for scripts;
  - 12 h lifetime, revoked on sign-out, password change and deactivation.
- [x] Passwords: scrypt hashes, at least 12 characters. Sign-in is throttled per email (429),
  and cookie-authenticated changes are checked against `Origin`.
- [x] Every route checks the session (401), the permission (403) and the site.
  - Records on other sites or in other organizations answer 404, and lists are filtered before
    paging.
  - Simulator control, the model registry and forced alert or prediction runs need
    `platform.control` (admins of the platform organization only).
- [x] WebSocket:
  - authenticated by cookie (same `Origin` only) or Bearer;
  - every event is filtered to the caller's sites (notification signals go only to their
    recipients);
  - the session is re-checked every 15 s, and the socket closes with 1008 when it ends.
- [x] Notifications go only to active people on the alert's site.
- [x] `python -m app.scripts.create_admin` creates the first organization admin (password
  from `ITW_ADMIN_PASSWORD` or a prompt, never on the command line).

### Audit
- [x] Recorded:
  - sign-ins and failed sign-ins;
  - invitations (sent, reissued, revoked, accepted);
  - role, site, name and active changes;
  - organization and site changes;
  - machine and sensor configuration;
  - alert, incident and work-order changes.
- [x] Each record has the actor, action, resource, site, organization, time and changed fields.
- [x] **Append-only:** a trigger rejects `UPDATE` and `DELETE` on `audit_log` (tested).
- [x] Settings → Audit log: search, action group, site and date filters, server-side paging.

### Web
- [x] Sign-in page, invitation acceptance page and a session check on every other page. A 401
  or a WebSocket close with 1008 returns to sign-in with `next` (in-app paths only).
- [x] Settings, with tabs for:
  - Organization & sites;
  - Team (invite, copy link, edit role and sites, reissue, deactivate, reactivate);
  - Roles & permissions (the server's table);
  - Audit log;
  - My account (password change).
- [x] The user menu shows the user's role, organization, sites and permission count.
- [x] Actions a role can't take are hidden or replaced by a short note. Whole pages show an
  access-denied panel naming the missing permission, the user's role and where to see the
  role table.
- [x] The Operations page lost its Team and Audit tabs, which moved to Settings; old links
  redirect.

### Migration `0008`
- Adds `organizations`, `site_memberships`, `auth_sessions` and `invitations`, and gives
  sites, users and the audit log an organization.
- Existing data:
  - The current site and users move into one organization, `default`.
  - Milestone 7 roles map to new ones: manager → site manager; engineer and technician →
    maintenance engineer; operator → operator. Those users keep access to every existing site.
  - Existing users have no password. An admin reissues their invitation from Settings → Team
    before they can sign in.
  - Audit rows get their organization, plus their site where the entity is on a machine.
- Upgrade → downgrade → upgrade is exercised by the test suite. It was also applied to the
  local Docker database with data in it (backed up first): 12 alerts, 1 incident, 1 work
  order and 33 audit rows were all kept and attributed.

### Tests
- API: **168 passed, 1 skipped** (the TimescaleDB-only hypertable test), up from 132.
  - `test_access.py` (30): 401 on every protected route, login, cookie flags, CSRF, Bearer
    tokens, throttling, password change, the invitation lifecycle, site manager limits,
    deactivation ending sessions, the full role matrix, site and organization isolation
    (404s, filtered lists and totals), platform controls, archived sites, the append-only
    audit log and its filters, and fleet overview figures.
  - `test_live_ws.py` (8): unauthenticated and invalid tokens, foreign origin, per-site
    filtering, nothing for another organization, a revoked session disconnecting, and
    filter unit tests.
  - Milestone 7 tests were updated to sign in, and now check that a viewer is refused and
    that another person's notification is a 404.
  - Ruff, ruff format and mypy `--strict` are clean.
- Web: **65 Vitest tests passed** (8 new: permission checks, grantable roles, safe `next`
  redirects, site scoping of requests). `tsc`, ESLint and `next build` are clean.
- ML: 113 passed (unchanged). Common: 20 passed. Simulator: 75 passed.
- `scripts/e2e_smoke.sh` now:
  - checks that the API refuses anonymous requests;
  - creates a run-specific admin, signs in and invites a site manager, a maintenance
    engineer and a viewer through real invitation links;
  - checks that the viewer is refused (403);
  - runs the milestone 7 workflow as those people;
  - checks the fleet overview and that the invitation is in the audit log.
  - Locally it passed against the running stack with the model-training steps left out,
    because they need a fresh stack. CI runs it in full.

### Live verification (Docker stack, simulated telemetry)
- After the rebuild, migration 0008 applied over the existing data. `create_admin` created the
  first admin.
- Through the API:
  - anonymous `/auth/me` returned 401;
  - sign-in set an `HttpOnly; SameSite=lax` cookie;
  - the fleet overview showed 10 machines, mean health 91.2 %, 1003.8 kWh over 24 h at
    68.9 % utilisation, and OEE and energy cost as unavailable;
  - an invitation was created, and `user.invited` appeared in the audit log.
- In the browser:
  - the invitation link opened "Join Default organization" as Viewer, and accepting it
    signed the viewer in;
  - `/fleet` rendered real figures;
  - `/simulator` showed the access-denied panel;
  - Settings → Team was read-only;
  - live monitoring streamed all 10 machines over the authenticated WebSocket.
- Found and fixed:
  - `next build` failed: the session check reads the URL, so the root layout now wraps it
    in `<Suspense>`.
  - The smoke test had a maintenance engineer assign an incident to someone else. The API
    rightly refused (403), so a site manager does it now.
  - Accepting an invitation could not return a token for scripts; it now takes
    `issue_token`, like sign-in.

### Known limitations
- No email delivery: invitation links are shown once to the inviter, who passes them on.
- No forgotten-password flow: people change their password while signed in (Settings → My
  account), and an invitation can't be reissued to someone who has already signed up. No SSO
  or MFA.
- The sign-in throttle and the live-event hub are in-process. With several API replicas, each
  keeps its own counts, so a shared store (Redis) is needed before scaling out.
- There is one simulator and one model registry per deployment, which is why only the
  platform organization controls them. Additional organizations can be created only with
  `create_admin --org`.
- OEE and energy cost are not computed (no production, quality or tariff data). The
  dashboard's ingest counters are deployment-wide, not per site.
- Mosquitto still accepts anonymous clients. Broker ACLs and TLS remain for the hardware
  milestone.

## Milestone 9 — Analytics, energy intelligence and operational optimisation ✅

Turns stored telemetry, predictions, alerts, incidents and work orders into energy and
operational analytics, explained insights, recommendations and a baseline-vs-optimised
comparison. Every figure is defined in [ANALYTICS.md](ANALYTICS.md). Telemetry in this
repository is simulated, and every figure, insight and recommendation says so.

### Data pipeline
- **Rollups.** `machine_rollups` holds 15-minute buckets built from per-minute averages.
  Duplicates count once, mixed sampling rates weigh each minute once, and gaps are not filled.
- **Refresh.** `RollupJob` refreshes the rollups incrementally every `ANALYTICS_INTERVAL_S`
  (default 60 s). It uses a watermark on `received_at` with a BRIN index, so late or replayed
  readings recompute their original buckets. The upsert is idempotent.
- **One code path for every view.** All analytics read only the rollups, through one scope
  resolver and one aggregation:
  - site access, range limits (≤ 366 days; hourly ≤ 31) and site time zones apply equally to
    the dashboard, CSV, report and optimisation;
  - additive sums mean no averages of averages.

### Energy and operations
- **Energy:**
  - kWh per period, site and machine, with share of total;
  - average and peak (1-minute) power and coverage — gaps lower energy and coverage says by
    how much;
  - kWh per running hour, load profile by hour of day, peak hours and `data_source`.
- **Operations:**
  - observed, uptime, downtime, running and idle hours; availability, utilisation and load;
  - time outside limits, health and the model degradation trend (slope and R²);
  - failures (high or critical incidents), and MTBF and MTTR only with ≥ 2 failures and
    ≥ 24 running hours (≥ 2 resolved for MTTR), otherwise `null` with the reason;
  - work orders created, completed, open and overdue, and mean repair time;
  - a paged machine table.

### Insights and recommendations
- **Insights** compare the range with the preceding 14 days (7–90 configurable):
  - load-normalised energy above the baseline, using a regression of power on load;
  - availability drop, more time outside limits, worsening model degradation and recurring
    anomalies.
  - Each insight has an explanation, evidence and confidence. Machines without enough data are
    listed as skipped. An open alert that already covers the condition is linked, not
    duplicated.
- **Recommendations** (`analytics_recommendations`, `AR-n`):
  - Prioritised by severity × impact × confidence, with their evidence; impact is measured
    evidence, never a projected saving.
  - Statuses are new / accepted / rejected / completed, with transitions enforced (409 on an
    invalid one) and audited.
  - Accepting can open an M7 work order. Completing that work order completes the
    recommendation.
  - Idempotent (one open per machine and condition). Rejections cool down for 7 days.
  - Health and anomaly conditions that M7 alerts or predictive-maintenance work orders already
    handle are skipped.
  - New permission `recommendations.manage` (site manager, maintenance engineer, org admin).

### Optimisation
- **Comparison.** `POST /analytics/optimization` runs the milestone-6 optimiser (reused, not
  copied) for up to 12 machines: current vs optimised power, health stress, energy per output
  and downtime risk.
- **What the user sees:** user weights, constraints, assumptions, and per-machine `ok` /
  `infeasible` / `error`.
- **Simulated vs measured.** Optimised figures are labelled simulated. Measured average power
  from the rollups is shown beside them as context. Nothing is sent to any machine.

### Web
- **`/analytics`:**
  - Filters: date range presets or custom, site, machine type, machine and period. They are
    kept in the URL.
  - Drill-down breadcrumb: organization → site → machine.
  - Four tabs:
    - **Energy:** KPI tiles, stacked bars by site, load profile, peak hours, site and machine
      tables.
    - **Operations:** availability and utilisation, downtime, degradation trend, machine table.
    - **Insights & recommendations:** accept, reject or complete actions, gated by permission.
    - **Optimisation:** weight sliders and the baseline vs optimised table.
- **Exports:** CSV for energy, operations, recommendations and the full report.
- **`/analytics/report`:** a light printable report with the same figures (Print → PDF).
- **Charts:** recharts with a dark categorical palette checked by the colour validator, and a
  legend only when there are two or more series.

### Migration `0009`
- Adds `machine_rollups`, `analytics_jobs` and `analytics_recommendations`, and a BRIN index on
  `machine_readings.received_at`. It only adds objects; nothing existing is changed.
- **Live run:** applied to the local Docker database after a backup
  (`local-backups/pre-m9-20261202-224132.dump`, verified with `pg_restore -l`). The first
  rollup run backfilled 8,557 buckets for 10 machines (2026-11-17 to 2026-12-02).

### Tests
- **API: 188 passed, 1 skipped**, up from 168.
- **`test_analytics.py` (17 tests):**
  - aggregation accuracy with mixed sampling rates, duplicates and gaps;
  - an idempotent refresh that takes late replays;
  - site time zones, range limits, MTBF/MTTR thresholds and pagination;
  - site and organization isolation, including the machine picker;
  - CSV equal to the JSON, and formula neutralisation;
  - a load-normalised energy insight;
  - the recommendation lifecycle with work order and audit, and the rejection cooldown;
  - a health insight linking the existing alert;
  - status freshness and priority values;
  - optimisation on the real fleet (no simulator commands) and its limits.
- `test_access.py` adds the analytics routes to the 401 checks. Ruff, ruff format and mypy
  `--strict` are clean.
- **Web: 75 Vitest tests passed** (10 new for the analytics helpers). `tsc`, ESLint and
  `next build` are clean.
- **Other packages:** ML 113 passed; Common 20 passed; Simulator 75 passed — all unchanged.
- **`scripts/e2e_smoke.sh`** now:
  - waits for the first rollup;
  - checks energy, operations and the report CSV header;
  - checks that a viewer is refused generating recommendations (403) while a site manager
    succeeds;
  - fetches `/analytics` and `/analytics/report`.
  - That section passed against the running stack. The full script needs a fresh stack and
    runs in CI.

### Live verification (Docker stack, simulated telemetry)
- **Stack.** After the rebuild, `api-init` applied 0009. The rollup job ran every minute, and
  the recommendation job created its first recommendation (recurring anomalies on GBX-501).
- **Browser, signed in as a viewer:**
  - **Energy:** 24,123.3 kWh over 7 days, 26.4 kW average, 105.8 kW peak and 54 % coverage.
    Coverage matches the days the stack was actually running.
  - **Operations:** 54.4 % availability, with 765.5 h of downtime from those offline days.
    MTBF and MTTR show "needs at least 2 failures" because only 1 incident was in range.
  - **Insights:** the availability drops, explained as missing telemetry.
  - **Optimisation:** the run button was disabled for the viewer role.
  - **Report:** the printable report showed the same totals.

### Known limitations
- Downtime cannot tell planned stops, network outages and failures apart without a production
  schedule. Availability recommendations ask people to confirm before opening an incident.
- Energy is reported power integrated per minute, not a utility meter. No tariff means no cost
  figures, and gaps understate energy (coverage shows by how much).
- Baselines need at least a day of history per machine; new machines are skipped, with a
  reason.
- Optimisation is simulation only and is only as good as the milestone-6 twin. Each run is
  limited to 12 machines.
- Browser checks of the accept/reject flow and of an optimisation run were not repeated here,
  because creating a test account was blocked in this environment. Both flows are covered by
  the API tests.

## Milestone 10 — AI Copilot and natural-language industrial intelligence ✅ (grounded mode verified; no live model run)

Natural-language questions about machines, sites and maintenance, answered only from the
records the user can already access. Design, configuration, security and limitations are in
[COPILOT.md](COPILOT.md).

### Copilot
- **Tools.** 20 read-only tools with Pydantic-validated arguments (extra fields refused). They
  cover machine status and sensor trends, health and failure risk, health change, anomalies,
  alerts, incidents, work orders, maintenance recommendations, fleet, energy, operations,
  insights, charts, simulation recommendations, optimisation comparison, the machine timeline
  and a work-order draft.
- **Access.** Every tool calls an existing `/api/v1` route in-process with the caller's own
  session, so role and site checks are the routes' own. There is no SQL tool, no write tool
  and nothing that commands machinery.
- **Agent loop.**
  - Anthropic Messages API with tools, a tool-call budget, an overall timeout and prompt
    caching.
  - Server-side fallback to the provider's default model when the requested one is
    overloaded. The serving model is recorded.
  - Provider errors, timeouts and an exhausted daily token budget fall back to grounded mode.
- **Grounded mode.** Without a key (or as the fallback), a keyword planner runs the same tools
  and renders their facts, labelled *Records only*.
- **Grounding check.** INC/WO/AR numbers and machine tags in a model answer that no tool
  returned (and the user did not type) are flagged.
- **Prompt injection.** Record text is sanitised, truncated and wrapped as untrusted data in
  tool results; the system prompt repeats the rule.
- **Failure risk.** Answers lead with the model's risk level (score against its calibrated
  threshold), then the raw score. Rankings sort by level first. Found during live
  verification: the raw scores on the synthetic models reach 88–100 % while the level is still
  *low*.

### Diagnosis and maintenance
- **`POST /copilot/machines/{id}/diagnosis`** returns:
  - measured facts (state, limit breaches, trend, alerts, anomaly episodes);
  - predictions (health, risk, RUL and anomaly assessment, with confidence and age);
  - what was unavailable;
  - freshness and evidence coverage.

  The model's interpretation appears only when a model is configured.
- **Maintenance assistant (`GET /copilot/maintenance`).** Predictive recommendations without a
  work order (with evidence), open analytics recommendations and open work orders.
- **Work orders.** `POST /copilot/maintenance/draft` validates a draft and creates nothing.
  The order is created through the existing `POST /work-orders` only after the user confirms.
  Viewers get 403, and duplicates get 409.

### Conversations, usage and limits
- **Conversations.** Owner-only conversations with titles (from the fast model when
  configured), rename, delete and retry. Messages store sources, tool calls, charts and the
  sites used. An answer is withheld on reopening if one of its sites is no longer accessible.
- **Usage.** `copilot_usage` records, per request:
  - kind and mode, and the model that served it;
  - tokens (including cache reads and writes), LLM and tool calls;
  - latency, estimated cost and the error kind.
- **Limits.**
  - Per-user requests per minute: 429 with `Retry-After`.
  - Daily token budget: once used up, answers switch to grounded mode.
- **Error counts.** Grounded fallbacks without a key or after the budget is used up are not
  counted as errors (this was found and fixed during live verification).

### Web
- **`/copilot`** has three tabs:
  - **Ask:** conversation list with search, rename and delete; suggestions in the empty state;
    answers with sources, tool calls, charts (bar or line plus a table) and warnings; retry;
    a grounded-mode banner.
  - **Maintenance assistant.**
  - **Usage.**
- **Contextual actions:**
  - a *Diagnose* panel on machine pages;
  - *Ask Copilot* on the fleet (compare sites, highest risk), incident and analytics pages, and
    *Explain* on each alert row.

  Each opens `/copilot` with the page context and the question in the URL.
- **Navigation.** A Copilot entry in the sidebar.

### Migration `0010`
- Adds `copilot_conversations`, `copilot_messages` and `copilot_usage`. It only adds tables.
- **Live run:** applied to the local Docker database after a backup
  (`local-backups/pre-m10-20261203-070424.dump`, verified with `pg_restore -l`: 73 table-data
  entries).

### Tests
- **API: 210 passed, 2 skipped**, up from 188 passed, 1 skipped.
- **`test_copilot.py`: 22 passed, 1 skipped.** It covers:
  - argument validation, and every tool against a seeded two-site world;
  - isolation across sites and organizations for model-chosen IDs;
  - injection text wrapped as data, and no write or command tools;
  - usage, tokens and cost on the served model, and invented identifiers flagged;
  - provider failure → grounded, the tool budget, the rate limit and the daily budget;
  - private conversations and history withheld after access loss; rename, delete and retry;
  - page context, diagnosis separation and missing evidence;
  - the maintenance assistant with confirmed creation (403 for a viewer, 409 on a duplicate);
  - usage scopes, prices, provider configuration, risk ranking by level, and the grounded eval
    dataset (17 cases).
- The live-model eval is skipped unless `COPILOT_LIVE_EVAL=1` and a key are set.
- Ruff, ruff format and mypy `--strict` are clean.
- **Web: 82 Vitest tests passed** (7 new for the copilot helpers: page context, the answer
  parser without HTML, in-app links only, usage formatting). `tsc`, ESLint and `next build`
  are clean.
- **Other packages:** ML 113 passed; Common 20 passed; Simulator 75 passed — all unchanged.

### Live verification (Docker stack, signed in as a viewer, no API key)
- `api-init` applied 0010, and `/copilot/status` reported grounded mode.
- **"Which machine has the highest failure risk?"** gave 10 machines from the latest stored
  predictions, each with model version, confidence and timestamp, and 10 prediction sources.
- **"Compare energy consumption across sites"** (from the Fleet button) gave 22,161.2 kWh for
  PLANT-A over 7 days with 50 % coverage, and a one-bar chart. The viewer only has PLANT-A.
- **Machine page *Diagnose*** (CMP-301):
  - state as a fact;
  - the prediction marked stale with its alarm threshold;
  - "no anomaly assessment" listed as unavailable;
  - evidence coverage low.
- **Maintenance assistant:** 0 predictive and 12 operational recommendations. The page told
  the viewer that their role can view recommendations but not create work orders.
- **Usage:** 4 requests, 0 tokens, $0, 0 errors.
- **Mobile (375 px).** The conversation list overflowed the screen; this was fixed and
  re-verified.
- **Not exercised live:** the alert *Explain* and incident buttons, because the viewer's site
  had no alerts or incidents at the time. They are covered by the tests.

### Known limitations
- No language model was called: no API key was configured, and paid calls need approval. The
  model loop is tested with a scripted provider. Answer quality with a real model is
  unmeasured until the live eval is run.
- Cost figures are estimates from `COPILOT_PRICES`. The defaults should be checked against the
  provider's current prices.
- The grounded planner matches keywords. Unrecognised questions get a fleet overview.
- The anomaly assessment comes from the API process's in-memory runtime, and is "unavailable"
  until that process has scored the machine.
- Conversation search covers titles only.
- `scripts/e2e_smoke.sh` has no Copilot step yet.

## Milestone 11 — Enterprise integrations and external data connectivity ✅ (simulated external systems only)

Connect the platform to industrial systems, external data, applications and files without
weakening tenant isolation or exposing credentials. Design, setup, the webhook signature recipe,
migration steps and limitations are in [INTEGRATIONS.md](INTEGRATIONS.md).

### Framework
- **Integrations** belong to one organization and one site, with a kind, a validated JSON
  configuration (unknown fields refused) and optionally the *name* of an `ITW_SECRET_*`
  environment variable holding the credential. Values are never stored, returned or logged.
- **IntegrationManager** starts, restarts (on a configuration change) and stops connectors,
  persists their status, counters and events, and is woken by API changes.
- **Status:** connected, degraded, error, connecting or disabled, with last attempt, last
  success, last error and a detail message.
- **Actions:** create, configure, enable/disable, test connection, retry now, delete; every
  change is audited.

### Industrial connectivity
- **Shared ingest.** Connectors call `IngestService.submit` with their organization and site,
  so readings get the built-in validation, de-duplication per machine and timestamp, state
  evaluation, alerting and analytics. A machine outside the connector's site is "unknown".
- **MQTT** (external brokers): TLS by default, username plus secret, topic filters, the machine
  from a topic level or a payload field (with an optional id map), metric paths, timestamp
  formats, sequence numbers and down-sampling. Persistent sessions at QoS 1; deterministic
  message ids make redeliveries de-duplicate. Malformed or oversize payloads are counted and
  explained, never stored.
- **OPC UA:** batched node reads per machine on a sampling interval, source timestamps, bad
  status codes reported, reconnection with back-off.
- **Simulated connector:** generated readings for a site's machines, stored with simulation
  truth and labelled *Simulated* everywhere.
- **Monitoring:** per-source counters (received, queued, stored, duplicates, rejected invalid,
  rejected unknown machine, dropped), a bounded event history and exponential back-off.

### External data
- **Weather** per site from Open-Meteo (no key) or OpenWeatherMap (key from `secret_env`),
  stored once per site, provider and observation time. No request without full
  configuration; missing values stay empty.

### Public API, webhooks and CSV
- **Public API** at `/api/v1/public`: machines, readings, telemetry ingest (≤ 500 per call),
  alerts, incidents, work orders and weather. API keys are hashed, shown once, scoped, limited
  to sites, expirable and revocable; requests are rate limited per key and logged. Keys work
  nowhere else.
- **Webhooks:** `alert.critical`, `incident.created`, `work_order.updated`,
  `machine.status_changed`. An outbox with unique (endpoint, event) rows, HMAC-SHA256
  signatures with timestamps, retries at 30 s → 2 h, failed deliveries with manual retry,
  automatic switch-off after repeated failures, a delivery log, a test action and secret
  rotation. Only public HTTPS targets; no redirects.
- **CSV:** machine and sensor import with a row-level preview (create / unchanged / conflict /
  error), refused while any row has an error, create-only. Exports of machines, sensors,
  alerts, incidents, work orders and weather; formula-like cells are neutralised.

### Health, monitoring and permissions
- **Integrations → Health:** status, last sync, errors and ingestion volume for each
  integration, plus webhook and public-API totals and (for platform operators) the built-in
  MQTT path. Prometheus metrics at `/api/v1/integrations/metrics`.
- **Permissions:** `integrations.manage` (organization admins, organization-wide) and
  `integrations.view` (site managers, their sites). CSV import needs `machines.configure`.
- **Retention:** API request log `API_REQUEST_RETENTION_DAYS` (30); webhook deliveries and
  connector events 30 days.

### Database
- Migration `0011` adds `integrations`, `integration_events`, `environment_readings`,
  `api_keys`, `api_requests`, `webhook_endpoints` and `webhook_deliveries`. It only adds
  tables.

### Verification
- **API tests:** 277 passed, 2 skipped. They include unit tests (payload mapping, config
  validation, signatures, SSRF checks, weather parsing), API tests (RBAC, tenant isolation,
  key scopes, expiry, revocation, rate limits, secrets never returned, CSV plans) and
  `simulated_external` tests: an in-process MQTT broker and OPC UA server, mocked weather
  providers and webhook receivers (signatures, duplicates, retries, failures, switch-off).
- **Web:** typecheck, lint, 92 unit tests and production build pass.
- **Docker:** migration `0011` applied to the local stack after a database backup; the public
  API refuses missing and invalid keys; `/integrations` shows the access-denied view to a
  Viewer. The admin view was not exercised in the browser (no admin session was used).

### Known limitations
- No real broker, PLC, weather API or webhook receiver was contacted; all external systems were
  simulated.
- OPC UA supports security policy *None* only (username/password optional).
- Run one API process with `INTEGRATIONS_ENABLED=true`; more would run each connector twice.
- Webhook targets are checked before each send, but a DNS answer could change between the
  check and the connection.
- `machine.status_changed` reports the latest state per scan interval.
- The Copilot has no integrations tool yet.

## Milestone 12 — Production readiness ✅ (single-server deployment; no external penetration test)

Hardening for a real deployment. Details:
[DEPLOYMENT.md](DEPLOYMENT.md), [OPERATIONS.md](OPERATIONS.md),
[BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md) and [SECURITY.md](SECURITY.md).

### Security
- Every API route module was reviewed (AI-assisted), along with auth/RBAC, WebSocket, MQTT,
  integrations, webhooks and configuration.
- Fixed:
  - **high** — an integration's secret variable could name another tenant's secret; each
    organization is now limited to its own `ITW_SECRET_<ORG>_` prefix;
  - **medium** — connector SSRF, webhook DNS rebinding (the connection is now pinned to the
    vetted IP), no request body limit, and an API-key rate-limit race;
  - **low** — work-order recommendation keys were checked across organizations, login
    password spraying was not slowed, and the alert-site check on incident linking was missing.
- Open items are listed in SECURITY.md.

### Observability and reliability
- Structured JSON logs with request and correlation IDs and secret redaction.
- Prometheus `/metrics`, `/readyz`, and generic 500s that carry the request ID.
- Supervised background workers with backoff and heartbeats.
- Database pool settings and an optional statement timeout.
- Graceful shutdown.
- The API refuses to start with unsafe settings in staging and production.

### Deployment, backups, CI/CD
- `deploy/docker-compose.prod.yml`:
  - Caddy with automatic HTTPS is the only published service;
  - an authenticated MQTT broker with ACLs;
  - `no-new-privileges`, memory limits and log rotation;
  - internal endpoints blocked at the proxy.
- `scripts/deploy.sh` takes a backup before deploying and waits for health.
- Backup, restore (into a new database only) and restore-test scripts.
- CI adds pip-audit, npm audit, gitleaks, Trivy config and image scans, shellcheck and
  Dependabot.
- A deploy workflow is off until `DEPLOY_ENABLED` is set. It deploys to staging after CI passes
  on `main`, and manual deploys need a SHA whose CI passed.

### Performance (measured)
- `/copilot` first-load JS went from 363 KB to 96 KB (gzip) by loading the chart library on
  demand.
- Readings history, 7 days in 5-minute buckets: 30–53 ms warm, 555 ms cold.
- Raw readings for 24 hours: 9 ms. Both run on ~717k readings.
- No index changes were needed.

### Verification
- API: 297 tests passed, 2 skipped (20 new). Ruff and mypy are clean.
- A restore test on the development database PASSED: alembic `0011` and 11 tables matched,
  in 7 s.
- An isolated staging stack was deployed with `scripts/deploy.sh` (`DOMAIN=localhost`,
  Caddy's internal CA). Checked against it:
  - HTTPS and the HTTP→HTTPS redirect;
  - security headers and request-ID echo;
  - 413 at both the proxy and the API;
  - internal endpoints return 404 through the proxy;
  - anonymous MQTT is refused, and authenticated simulator ingest works;
  - metrics are token-protected;
  - JSON logs.

### Known limitations
- No public domain or real certificate was used. Staging ran on localhost with a self-signed
  certificate, so the browser pane could not open it.
- Authenticated pages were not re-checked in a browser under the production CSP.
- Off-site backup copying is documented but not automated.
- The login throttle and live hub are per process: run one API replica.
- The web CSP still allows `'unsafe-inline'`.
- No third-party penetration test has been done.

## Milestone 13 — Mobile app ✅ (no device build or end-to-end push test yet)

This milestone extends the existing Expo app in `apps/mobile` into a field companion. It uses
the same API, sessions, roles, sites and Copilot as the web app; there is no second backend.
Setup, configuration and the full list of limitations are in [MOBILE.md](MOBILE.md).

### App
- **Sign-in:**
  - a Bearer session token (`issue_token: true`) kept in the Keychain or Keystore;
  - a restore that verifies with the server, plus an offline restore marked unverified;
  - sign-out at expiry or on any 401, which also wipes the cache;
  - controls shown per role and site, while the API still enforces every permission.
- **Dashboard:**
  - health, active alerts, unresolved critical, open and overdue maintenance;
  - a site picker, a needs-attention list and trend charts;
  - pull-to-refresh, loading and error states.
- **Machines:**
  - a list with search, state and type filters, and sorting;
  - live readings and state over `/ws/live` with backoff reconnects;
  - a detail screen: live metrics, 1 h / 24 h / 7 d charts with the alarm limit, health and
    failure risk, anomaly episodes, and the maintenance and incident timeline.
- **Alerts and incidents:**
  - an alert centre with filters;
  - alert detail with the recommended action, acknowledge or resolve (with a note), and
    opening an incident;
  - incident detail with status changes (a resolution is required to resolve), assign to
    me, investigation notes, timeline, and linked alerts and work orders.
- **Maintenance:**
  - assigned to me, all open, pending, overdue and completed lists;
  - work-order detail with the issue, instructions, priority and due date;
  - status changes (completion notes are required; preset schedule times), notes, and the
    machine's maintenance history.
- **Copilot:**
  - the existing backend, opened with context from machine, alert, incident and work-order
    screens;
  - sources linked to app screens, grounded or model mode shown, retry and rate-limit
    messages, conversation history;
  - conversations are never cached.
- **Inbox and settings:**
  - the inbox with mark read and read all;
  - account, sites, push status, server status and sign-out.
- **Poor networks:**
  - request timeouts and a per-user read-only cache (7 days);
  - offline, stale and live-paused banners;
  - cached copies are dropped on 403/404, and writes are never queued.

### Push notifications
- **Backend:**
  - the `push_devices` table (migration `0012`);
  - `GET/POST /notifications/devices` and `POST /notifications/devices/unregister`;
  - a `push` channel that posts to the Expo push service (APNs/FCM) after commit, in a
    background task.
- **Pushed and not pushed.** Critical alerts, incidents opened or assigned, and maintenance
  assigned, due or overdue are pushed. Status changes stay in the inbox.
- **Payload.** Generic lock-screen text and record ids only. Tokens are masked and never
  logged, and `DeviceNotRegistered` disables a device.
- **App:** it registers after a verified sign-in, unregisters on sign-out, creates private
  Android channels, and routes taps (including cold start and after sign-in).
- **Switch.** Off unless `NOTIFICATION_CHANNELS=in_app,push`.

### Verification (actual results)
- API: 304 passed, 2 skipped. The 7 new push tests run against a fake Expo endpoint, with no
  call to Expo. Ruff and mypy are clean on 163 files.
- Migration `0012`:
  - upgrade, downgrade and upgrade again on the test database;
  - applied to the local Docker database after a backup
    (`local-backups/pre-m13/industrialtwin-20261203T095634Z.dump`).
- Web: lint, types and 92 tests are unchanged and pass.
- Mobile:
  - Expo lint and strict TypeScript are clean, with typed routes generated, so every in-app
    link is type-checked;
  - Jest: 52 tests in 11 suites;
  - `expo export` builds the iOS and Android JS bundles;
  - `expo prebuild` into a temporary folder: the Android manifest has `POST_NOTIFICATIONS`
    and the default notification channel, and the iOS project has the `aps-environment`
    entitlement.
- Two bugs found by the tests were fixed:
  - the live feed did not connect when the app state was `unknown` at cold start;
  - a 404 or 403 kept showing the cached copy of a record.
- CI now runs the mobile tests and both bundle exports.

### Known limitations
- No build was run on a device, simulator or emulator: there is no Xcode or Android SDK on
  the build machine.
- Push has not been tested end to end with APNs/FCM. That needs an EAS project and
  credentials (see MOBILE.md).
- Authenticated screens were not checked visually in a browser preview here.
- The web preview has no live feed: a browser WebSocket cannot send the Bearer header.
- Copilot charts are summarised as text on mobile.
- There is no session refresh; users sign in again after 12 h.
- Work orders are scheduled with preset times; there is no date picker.
- `app.json` uses the placeholder identifier `com.example.industrialtwin`.
- `expo-doctor` reports newer patch or minor versions of `expo`, `expo-router` and
  `@expo/ui` than the versions pinned before this milestone.
