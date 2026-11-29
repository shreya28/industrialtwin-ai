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
- No authentication on REST, WebSocket or MQTT (milestone 6).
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
- [ ] CI for this branch — pending (not pushed yet)

### Known limitations
- Synthetic data only. Degradation is easy on this simulator (R² ≈ 0.99); expect far less on real machines.
- Few failing test lives, so failure-risk and RUL metrics have wide, unreported uncertainty.
- Failure-risk outputs are ranking scores, not calibrated probabilities.
- RUL is the weakest task; the logistic baseline is competitive on failure risk.
- Faults much faster than the training lives are detected late, and confidence doesn't flag them.
- No anomaly detection, explanations (SHAP) or retraining loop yet (M5+).
