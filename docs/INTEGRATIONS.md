# Integrations (milestone 11)

This document covers how IndustrialTwin AI connects to external systems:

- **Connectors** bring readings in from an MQTT broker, an OPC UA server or a simulated source.
- **Weather sources** add outdoor conditions for a site.
- **The public REST API** lets authorised applications read data and send readings, using API keys.
- **Webhooks** push critical alerts, incidents, work-order changes and machine status changes to your systems.
- **CSV** handles importing machine and sensor metadata and exporting data.
- **A health view and metrics** show how all of the above is doing.

Everything here runs inside the API service, and all of it is managed at **Integrations** (`/integrations`) in the dashboard.

> **What was verified, and how.** Every integration was tested against *simulated* external systems:
>
> - an in-process MQTT broker (amqtt);
> - an in-process OPC UA server (asyncua);
> - mocked HTTP transports standing in for the weather providers and webhook receivers.
>
> These tests carry the `simulated_external` pytest marker. No real third-party broker, PLC, weather API or webhook receiver was contacted during development. Before relying on any connector in production, test it against the real system with the **Test connection** action.

## Contents

1. [Concepts](#1-concepts)
2. [Configuration and secrets](#2-configuration-and-secrets)
3. [Connectors](#3-connectors)
4. [Weather sources](#4-weather-sources)
5. [Public API](#5-public-api)
6. [Webhooks](#6-webhooks)
7. [CSV import and export](#7-csv-import-and-export)
8. [Monitoring](#8-monitoring)
9. [Permissions](#9-permissions)
10. [Migration instructions](#10-migration-instructions)
11. [Environment variables](#11-environment-variables)
12. [Limitations](#12-limitations)

## 1. Concepts

An **integration** belongs to one organization and one site. It has:

- a kind: `mqtt`, `opcua`, `simulated` or `weather`;
- a validated JSON configuration;
- optionally, the *name* of an environment variable that holds its credential.

Every connector hands its readings to the same `IngestService` used by the built-in MQTT path. Those readings therefore get exactly the same treatment as built-in telemetry:

- **validation:** plausible ranges, and no future timestamps;
- **de-duplication:** one reading per machine and timestamp;
- **downstream processing:** state evaluation, alerting, anomaly detection and analytics.

A connector can only feed machines at its own site. The ingest layer checks both the organization and the site, and counts a reading for any other machine as "unknown machine".

```
external system ─▶ Connector ─▶ IngestService.submit(org, site) ─▶ readings / state / alerts
                      │
                      └─ status, counters, events ─▶ IntegrationManager ─▶ integrations table
```

The **IntegrationManager** keeps connectors in step with the database:

- It starts, restarts (when the configuration changes) and stops connectors.
- It writes their status and counters to the database every `INTEGRATION_STATUS_INTERVAL_S` seconds.
- It is woken immediately when an integration is created, changed or retried.

**Status values:**

| Status | Meaning |
|---|---|
| `connected` | Working. For weather sources, the last sync succeeded. |
| `degraded` | Working, but an error has occurred in the last 5 minutes since the last success. Typical causes are rejected payloads or a retry. |
| `error` | Failing; the connector is retrying with back-off. |
| `connecting` | Starting up. |
| `disabled` | Switched off. |

**Retries.** A failed session is retried with exponential back-off from 2 s up to 60 s, with jitter. An invalid configuration waits the full 60 s between attempts. **Retry now** skips the wait.

## 2. Configuration and secrets

**Credentials are never stored, returned, logged or shown.** An integration that needs a password or key stores only the *name* of an environment variable on the API server.

- The name must match `ITW_SECRET_[A-Z0-9_]{1,52}`. The prefix means an integration can never read `DATABASE_URL` or any other server setting.
- **Each organization may only use its own prefix** (since milestone 12): `ITW_SECRET_<ORG SLUG>_`, with the slug upper-cased and every character other than a letter or digit turned into `_`. For example, the organization `plant-a` uses `ITW_SECRET_PLANT_A_BROKER`. Only the platform organization (`PLATFORM_ORG_SLUG`) may use any `ITW_SECRET_` name. The connector catalog returns the caller's prefix as `secret_env_prefix`. The rule is checked on save, on **Test**, and again when a connector starts.
- The API reports only whether the variable is set (`secret_configured`).
- Configuration models forbid unknown fields, so a field such as `password` is rejected instead of being saved in the JSON.

To give a connector its credential:

1. Set the variable in the API service's environment. With Docker Compose, add it under the `api` service's `environment:` (or in a `docker-compose.override.yml`), then recreate the container.
2. Put the variable's name in the integration's **Secret environment variable** field.

**Webhook signing secrets** are derived rather than stored:

```
secret = "whsec_" + HMAC-SHA256(INTEGRATIONS_SECRET_KEY, "webhook:<endpoint id>:<version>")
```

- Without `INTEGRATIONS_SECRET_KEY` (at least 32 characters), webhooks cannot be created or sent.
- Changing `INTEGRATIONS_SECRET_KEY` changes every webhook secret.
- **Rotate secret** increments the version, which changes one endpoint's secret.

## 3. Connectors

**Network targets** (since milestone 12): before every session, the API resolves an MQTT broker or OPC UA server address and refuses private, loopback and link-local addresses, unless `CONNECTOR_ALLOW_PRIVATE_TARGETS` allows them (on by default only in development and test). This stops an organization admin from pointing a connector at the platform's own database, Redis or a cloud metadata service. A refused target is reported like a configuration error.

### MQTT (`mqtt`): an external broker with a payload mapping

| Setting | Meaning |
|---|---|
| `host`, `port` (8883), `tls` (true), `tls_ca_file` | Broker address. TLS is on by default. `tls_ca_file` must be a file inside `INTEGRATIONS_CA_DIR` on the API server. |
| `username`, `client_id` | `username` is optional; the password comes from `secret_env`. |
| `topics` | 1–20 subscription filters (`+` and `#` allowed). |
| `qos` | `0`, or `1` (the default). With qos 1 the session is persistent, so messages queued while the connector was offline are delivered on reconnect. |
| `machine_from` | `topic` or `payload`: where to find the machine. |
| `machine_topic_level` / `machine_field` | The topic level (0-based) or the payload path (`a.b.c`) that holds the machine identifier. |
| `machine_map` | Optional map from external identifier to machine tag, for example `{"pump7": "PMP-7"}`. Without it, the identifier must be the tag. |
| `metrics` | Map from metric to payload path, for example `{"temperature_c": "temp"}`. Allowed metrics: `temperature_c`, `vibration_mm_s`, `pressure_bar`, `current_a`, `power_kw`, `rpm`, `utilization_pct`. |
| `timestamp_field`, `timestamp_format` | `iso`, `epoch_s` or `epoch_ms`. Without `timestamp_field`, the time of receipt is used. |
| `seq_field` | Optional sequence number. |
| `min_interval_s` | Down-sampling: keep at most one reading per machine per interval. |

**How payloads are handled:**

- Payloads must be JSON objects of no more than 64 KiB.
- A payload that is malformed, missing the machine, or contains a non-numeric metric is rejected and counted as `rejected_invalid`. The connector keeps running and records the reason in its events.
- Each reading gets a deterministic message id (a UUIDv5 of the integration, machine and timestamp). A redelivered message therefore deduplicates even across reconnects.

### OPC UA (`opcua`): a server polled node by node

| Setting | Meaning |
|---|---|
| `endpoint` | `opc.tcp://host:port/path` |
| `username` | Optional; the password comes from `secret_env`. |
| `sampling_interval_s` (5), `timeout_s` (10) | Poll period and per-request timeout. |
| `machines` | List of `{tag, nodes: {metric: nodeId}}`, for example `{"tag": "PMP-101", "nodes": {"temperature_c": "ns=2;s=PMP101.Temp"}}`. |

**How readings are taken:**

- Values are read in one batched `Read` per poll.
- The reading uses the server's source timestamp. A node with a bad status code or a non-numeric value is left empty for that reading and reported in the connector's events.
- A connection or read failure moves the connector to `error` and reconnects with back-off.

### Simulated (`simulated`): generated data for development and testing

| Setting | Meaning |
|---|---|
| `interval_s` (5) | Generation period. |
| `tags` | Machines at the site to feed. An empty list means all of them. |
| `seed` | Optional seed for reproducible output. |

Readings are stored with simulation ground truth, so dashboards label them **Simulated** and they cannot be mistaken for real sensor data. The connector's **Test connection** result also says that no external system was contacted.

## 4. Weather sources

`weather` integrations store outdoor conditions for a site in `environment_readings`. Each observation is stored once per site, provider and time.

| Setting | Meaning |
|---|---|
| `provider` | `open_meteo` (no key needed) or `openweathermap` (key in `secret_env`). |
| `latitude`, `longitude` | The site's location. |
| `interval_s` | Polling period: 900 s by default, at least 300 s. |

**What is and isn't done with the data:**

- Requests are made only when an integration is enabled and fully configured. An OpenWeatherMap source without its key makes **no** request and reports the missing variable.
- Values are stored as the provider returned them. Missing fields stay empty. Nothing is estimated, interpolated or simulated.
- A failed fetch stores nothing and marks the integration as failing.

Observations are available through:

- `GET /api/v1/public/environment`, with the `environment:read` scope;
- the `environment` CSV export.

## 5. Public API

Base path: `/api/v1/public`. The OpenAPI document at `/docs` lists every route under the **public** tag.

**Authentication** uses a header, either of:

```
X-API-Key: itw_<prefix>_<secret>
Authorization: Bearer itw_<prefix>_<secret>
```

**Keys:**

- An organization admin creates a key under **Integrations → API keys**.
- A key has scopes, sites (a list, or all sites), an optional expiry and a rate limit.
- The full key is shown **once**. Only its SHA-256 hash is stored.
- Revoked and expired keys stop working immediately.

**Isolation from the rest of the API:**

- API keys work only on `/api/v1/public`.
- Session cookies don't work there.
- No admin, user-management or configuration endpoint is reachable with a key.

| Route | Scope | Notes |
|---|---|---|
| `GET /me` | any | The key's organization, scopes and sites. |
| `GET /sites` | any | Sites the key may reach. |
| `GET /machines`, `GET /machines/{id}` | `machines:read` | Includes sensors and current state. |
| `GET /machines/{id}/readings` | `telemetry:read` | `start`, `end`, `limit`. |
| `POST /telemetry` | `telemetry:write` | Up to 500 readings, `{machine_id, timestamp, metrics, message_id?, seq?}`. Returns `202 {accepted, rejected, errors[]}`. |
| `GET /alerts`, `/incidents`, `/work-orders` | `alerts:read`, `incidents:read`, `work_orders:read` | Paged; filter by `site_id`. |
| `GET /environment` | `environment:read` | Weather observations. |

**Telemetry sent through the API** is validated like MQTT telemetry and deduplicated per machine and timestamp. A client can also supply its own `message_id` for de-duplication.

**Rate limit:**

- The limit is per key, per minute: `API_KEY_REQUESTS_PER_MINUTE` (default 120), or a lower per-key limit.
- An exceeded limit answers `429` with `Retry-After`.

**Auditing:**

- Every keyed request is logged in `api_requests` (method, path, status, duration, client IP). It is visible per key in the dashboard.
- The log is kept for `API_REQUEST_RETENTION_DAYS` days.
- Creating and revoking keys is recorded in the audit log.

Example:

```bash
curl -s -H "X-API-Key: $ITW_KEY" http://localhost:8000/api/v1/public/machines
```

## 6. Webhooks

| Event | When |
|---|---|
| `alert.critical` | An alert is or becomes critical and is not resolved. |
| `incident.created` | A new incident is opened. |
| `work_order.updated` | A work order is created or changed (one event per change). |
| `machine.status_changed` | A machine's operating state changes. |
| `webhook.test` | Sent only by the **Send test** action. |

**Delivery** uses an outbox:

1. Every `WEBHOOK_INTERVAL_S` seconds, new events are written to `webhook_deliveries`, unique per (endpoint, event key). An event is therefore queued at most once per endpoint, however often it is scanned.
2. Due deliveries are claimed with `FOR UPDATE SKIP LOCKED` and sent as an HTTP POST with a JSON body.
3. A `2xx` answer counts as delivered.
4. Anything else is retried after 30 s, 2 min, 10 min, 30 min and 2 h, up to `WEBHOOK_MAX_ATTEMPTS` attempts in all. After that the delivery is marked **failed**.
5. Failed deliveries can be retried by hand. Delivered events are never re-sent.
6. An endpoint with `WEBHOOK_DISABLE_AFTER_FAILURES` consecutive failures is switched off. The reason is shown in the dashboard.

Body:

```json
{"id": "<delivery id>", "type": "incident.created", "created_at": "…",
 "organization_id": "…", "data": { … }}
```

Headers:

- `X-ITW-Event`
- `X-ITW-Delivery`: stable across retries, so use it to de-duplicate.
- `X-ITW-Timestamp`
- `X-ITW-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`

**Verifying a delivery (Python):**

```python
import hashlib, hmac, time

def verify(secret: str, header: str, body: bytes, tolerance_s: int = 300) -> bool:
    fields = dict(part.split("=", 1) for part in header.split(","))
    t, sig = int(fields["t"]), fields["v1"]
    if abs(time.time() - t) > tolerance_s:
        return False  # replayed or delayed
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)
```

**Targets:**

- Targets must be `https` URLs whose host resolves to public addresses only. Private, loopback, link-local and metadata addresses are refused, both when the endpoint is saved and before each send.
- Redirects are not followed.
- `WEBHOOK_ALLOW_HTTP` and `WEBHOOK_ALLOW_PRIVATE_TARGETS` relax these rules for local testing only.

**Retention.** Delivered and failed deliveries are pruned after 30 days. Connector events are pruned after 30 days.

## 7. CSV import and export

### Import

**Integrations → Import & export** imports machines or sensors. It needs `machines.configure` on the target sites.

**Columns:**

- **Machines:** `site_code, tag, name, asset_type` (required); `status, manufacturer, model, serial_number, rated_power_kw, rated_speed_rpm, commissioned_on` (optional).
- **Sensors:** `site_code, machine_tag, tag, name, sensor_type, unit, sampling_rate_hz` (required); `mount_point, is_active, warn_low, alarm_low, warn_high, alarm_high` (optional).

**Preview** validates every row and shows the plan. Each row is one of:

| Outcome | Meaning |
|---|---|
| `create` | A new row. |
| `unchanged` | Already exists and is identical. |
| `conflict` | Already exists with different values. It is listed and left unchanged. |
| `error` | The row fails validation. Each error is reported with its line number. |

**Rules for the import itself:**

- The import is **create-only**. Existing machines and sensors are never updated or deleted.
- The import is refused, with nothing created, while any row has an error.
- Rows are created in one transaction.
- Limits are 1 MB and 2,000 rows.

### Export

Exports are available for machines, sensors, alerts, incidents, work orders and weather observations.

- An export covers the caller's sites, or the site chosen in the header.
- Machine and sensor exports use the import columns, so an export re-imports as `unchanged`.
- Text cells that a spreadsheet would run as a formula are prefixed with `'`.

## 8. Monitoring

**Integrations → Health** shows, for every integration:

- its status and detail;
- its last successful sync;
- its volume counters (received, stored, duplicates, rejected, dropped);
- its last error.

It also shows:

- a **Needs attention** list;
- for organization admins, webhook and public-API totals;
- for platform operators, the built-in MQTT ingest.

Each integration's page lists its recent events (connects, disconnects, errors and test results) with actionable messages, and has **Test connection**, **Retry now**, **Enable/Disable** and **Configure** actions.

`GET /api/v1/integrations/metrics` returns the following in Prometheus text format. It is session-authenticated and limited to organization admins (`integrations.manage`).

- `itw_integration_up`
- `itw_integration_readings_total{outcome=…}`

Logs are structured: each line carries the integration id and name, and never a credential.

## 9. Permissions

| Permission | Role | Allows |
|---|---|---|
| `integrations.manage` | Organization admin (organization-wide) | Create and configure integrations, API keys and webhooks; test, retry, delete. |
| `integrations.view` | Site manager (assigned sites) | See integration status for their sites. |

- CSV import uses `machines.configure`. CSV export uses `site.view` on each exported site.
- Every change is recorded in the audit log.
- All queries are filtered by organization. Ids from another organization answer `404`.

## 10. Migration instructions

Migration `0011_integrations` adds seven tables:

- `integrations`
- `integration_events`
- `environment_readings`
- `api_keys`
- `api_requests`
- `webhook_endpoints`
- `webhook_deliveries`

It changes no existing table, and downgrading drops only these seven tables.

1. **Back up first:**
   ```bash
   docker compose exec -T db pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB" > local-backups/pre-m11-$(date +%Y%m%d-%H%M%S).dump
   ```
2. **Optional:** set `INTEGRATIONS_SECRET_KEY` in `.env` to enable webhooks:
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
   ```
3. **Rebuild and apply:**
   ```bash
   docker compose build api api-init web && docker compose up -d api-init api web
   ```
   `api-init` runs `alembic upgrade head`.
4. **Outside Docker:**
   ```bash
   cd services/api && alembic upgrade head
   ```
   This needs `DATABASE_URL` and `REDIS_URL`.

To roll back, run `alembic downgrade 0010`. This deletes all integration settings, keys, webhook history and weather observations.

## 11. Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `INTEGRATIONS_ENABLED` | `true` | Runs connectors and the webhook job in this API process. |
| `INTEGRATIONS_SECRET_KEY` | (unset) | 32+ characters. Derives webhook signing secrets. Without it, webhooks are unavailable. |
| `INTEGRATION_STATUS_INTERVAL_S` | `15` | How often connector status and counters are saved. |
| `WEBHOOK_INTERVAL_S` | `5` | Event scan and send period. |
| `WEBHOOK_TIMEOUT_S` | `10` | Per-request timeout. |
| `WEBHOOK_MAX_ATTEMPTS` | `6` | Attempts before a delivery is failed. |
| `WEBHOOK_DISABLE_AFTER_FAILURES` | `50` | Consecutive failures before an endpoint is switched off. |
| `WEBHOOK_ALLOW_HTTP` / `WEBHOOK_ALLOW_PRIVATE_TARGETS` | `false` | Local testing only. |
| `API_KEY_REQUESTS_PER_MINUTE` | `120` | Default and maximum per-key rate. |
| `API_REQUEST_RETENTION_DAYS` | `30` | Public API request log retention. |
| `OPEN_METEO_URL`, `OPENWEATHERMAP_URL`, `WEATHER_TIMEOUT_S` | provider defaults, `10` | Weather endpoints and timeout. |
| `ITW_SECRET_<ORG>_*` | (unset) | Connector credentials, referenced by name from integrations. Each organization uses its own prefix (section 2). |
| `CONNECTOR_ALLOW_PRIVATE_TARGETS` | `true` in development/test, otherwise `false` | Lets MQTT and OPC UA connectors reach private, loopback and link-local addresses. In staging and production, enable it only for an on-premises deployment whose brokers or PLCs are on the local network. |
| `INTEGRATIONS_CA_DIR` | (unset) | Directory of CA certificates that `tls_ca_file` may refer to. Files outside it are refused. |

## 12. Limitations

- **OPC UA:** only security policy *None* is supported, with username and password authentication optional. Signed or encrypted sessions (certificates) are not yet supported, so use OPC UA only on a trusted network.
- **No live external system was used.** All MQTT, OPC UA, weather and webhook behaviour was verified against simulated systems (see the note at the top).
- **Single process.** Connectors run in each API process that has `INTEGRATIONS_ENABLED=true`. Run one such process. Webhook delivery is safe across processes, because of the outbox and `SKIP LOCKED`, but two processes would each run every connector. Readings would still be deduplicated, but the external system would see the load twice.
- **DNS rebinding** (fixed in milestone 12). Webhook targets are resolved and checked before each send, and the connection goes to the checked IP address, with the original `Host` header and TLS server name.
- **`machine.status_changed`** reports the latest state per scan. Several changes within one `WEBHOOK_INTERVAL_S` collapse into the last one.
- **Rate limiting** counts requests from the database log. It is accurate across processes, but adds one indexed query per keyed request.
- **The Copilot has no tool for integrations yet.** Integration health is not part of Copilot answers.
