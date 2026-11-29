# IndustrialTwin AI — machine simulator

An asyncio process that simulates the machines in [`fleet.json`](fleet.json) and publishes
their telemetry over MQTT. It is controlled over MQTT too (start/stop, speed, machine selection,
fault scenarios), normally through the API's `/api/v1/simulator/*` endpoints or the dashboard.

```bash
python3 -m venv .venv
.venv/bin/pip install -e ../../libs/python/industrialtwin-common -e ".[dev]"
SIM_MQTT_HOST=localhost .venv/bin/python -m industrialtwin_sim
```

## Configuration (environment)

| Variable | Default | Meaning |
|---|---|---|
| `SIM_MQTT_HOST` / `SIM_MQTT_PORT` | `localhost` / `1883` | Broker |
| `SIM_MQTT_USERNAME` / `SIM_MQTT_PASSWORD` | unset | Broker credentials, if required |
| `SIM_FLEET_FILE` | `fleet.json` | Machines to simulate |
| `SIM_PUBLISH_INTERVAL_S` | `1.0` | Seconds between readings (0.2–60) |
| `SIM_TIME_SCALE` | `1` | Simulated seconds per real second for scenarios/degradation (1–600) |
| `SIM_AUTOSTART` | `true` | Start publishing immediately |
| `SIM_SEED` | unset | Fixed seed for reproducible data |

## Model

`industrialtwin_sim/physics.py` derives every reading from a few hidden state variables, so
readings are correlated like real data: utilisation (an Ornstein–Uhlenbeck process) sets speed
on VFD machines; speed and load set shaft power (affinity laws: P ∝ n³ for pumps and fans);
power over efficiency gives electrical input and current (I = P / (√3·V·pf)); input power
drives temperature through a first-order thermal lag; vibration grows with speed² and with
loss of health. All updates are exact discretisations, so large time steps stay stable.

Scenarios (see the root README for the table) ramp in over simulated time and persist until
the machine is reset. `comm_failure` stops a machine publishing; `sensor_disconnect` sends
`null` for one metric. Each message carries the ground-truth scenario and health in `sim`.

## Tests

```bash
.venv/bin/pytest
```

They check the correlations, the affinity law, thermal lag, that healthy machines stay within
their limits for 6 simulated hours, that **every scenario pushes every machine past a warning
limit**, determinism with a seed, and command handling.

`fleet.json` limits were calibrated from 3 simulated days of healthy running (p0.5/p99.5 plus
margins). If you change the physics, re-check that the limits still make sense.
