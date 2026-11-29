# IoT sensor simulator — not yet implemented

**Status: planned (milestone 2).** This directory is reserved; there is no code here yet.

Planned design:

- Python 3.13 process using `paho-mqtt`, publishing to the Mosquitto broker from `docker-compose.yml`.
- Simulates rotating equipment (pump, motor, compressor) with physically motivated signals:
  vibration RMS, bearing temperature, motor current, discharge pressure, flow rate, RPM.
- Injectable degradation modes (bearing wear, cavitation, misalignment) with ground-truth labels,
  so anomaly-detection and RUL models can be evaluated against known failures.
- Topic scheme: `plant/{site}/{asset_id}/telemetry` (JSON, 1–10 Hz) and `plant/{site}/{asset_id}/events`.
- Deterministic seeds for reproducible datasets.

Real hardware (ESP32 / industrial gateways) will later publish to the same topics, so nothing
downstream changes when the simulator is replaced.
