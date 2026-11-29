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
