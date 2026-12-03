# Operations (milestone 12)

How to see what a running IndustrialTwin AI deployment is doing, and what to do when it
misbehaves. Deployment itself is covered in [DEPLOYMENT.md](DEPLOYMENT.md), and backups in
[BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md).

## 1. Logs

- **Format.** `LOG_FORMAT=json` writes one JSON object per line. `text` is for humans. The
  default is `text` in development and test and `json` everywhere else. `LOG_LEVEL` defaults to
  `INFO`.
- **Fields.** Each line has `ts`, `level`, `logger` and `message`, plus `request_id` and
  `correlation_id` whenever the line was written while handling a request.
- **Access log.** The API writes its own access log (uvicorn's is disabled). Each line has
  `method`, `route` (the route *template*, such as `/api/v1/machines/{machine_id}/readings`,
  never the raw path, so IDs and invitation tokens stay out of logs), `status`,
  `duration_ms` and `client_ip`. `/healthz`, `/readyz` and `/metrics` are not logged.
- **Redaction.** A filter on every handler scrubs these from messages and from extra fields:
  - API keys (`itw_<id>_<secret>`);
  - `Bearer` tokens;
  - passwords in URLs (`scheme://user:pw@host`);
  - `sk-…` keys;
  - any extra field named like `password`, `secret`, `token`, `api_key`, `authorization` or
    `cookie`.

  The filter is a safety net. Code must still not log secrets in the first place.
- **Where.** Containers use Docker's `json-file` driver, capped at 5 × 20 MB per service. Read
  logs with `docker compose … logs -f api`. Caddy writes JSON access logs to its stdout.

### Following a request

Every response has an `X-Request-ID` header. A caller's own `X-Request-ID` is kept if it is
safe (1–128 characters of `A-Za-z0-9._:-`); otherwise a new ID is generated. `X-Correlation-ID`
is handled the same way and defaults to the request ID. Pass a correlation ID across services
to tie their log lines together.

An unhandled error returns `{"detail": "Internal server error", "request_id": "…"}` with no
stack trace or exception text. To find the cause, search the API log for that request ID:

```bash
docker compose -p industrialtwin-prod logs api | grep '"request_id": "<id>"'
```

## 2. Health and readiness

| Endpoint | Meaning | Public through the proxy |
|---|---|---|
| `GET /healthz` | The process is running (liveness). | yes |
| `GET /api/v1/health` | Database and Redis reachability, version, environment. | yes |
| `GET /readyz` | 200 only when the database answers, the schema is at the migration head the code expects, and the background workers have started. Returns 503 with a JSON report otherwise. | no (404) |
| `GET /metrics` | Prometheus metrics (section 3). | no (404) |

The API container's Docker healthcheck calls `/readyz`. So does `deploy.sh`, through
`docker compose up --wait`. A process that started against an un-migrated database therefore
never becomes healthy. The readiness report also lists each worker's state, restart count and
staleness. A stuck worker does **not** make the API unready: one stuck job should not take the
whole API out of rotation. Alert on it instead (section 4).

To read the report from the server:

```bash
docker compose -p industrialtwin-prod exec api python -c \
  "import urllib.request;print(urllib.request.urlopen('http://localhost:8000/readyz').read().decode())"
```

## 3. Metrics

`/metrics` is served on the API's internal port. The proxy never exposes it. Settings:
- `METRICS_ENABLED` (default `true`).
- `METRICS_TOKEN`, sent as `Authorization: Bearer <token>`. In staging and production
  `/metrics` returns 404 unless a token is set. A wrong token gets 401.

Scrape it from the Docker network, or from the host through an SSH tunnel. Never publish it.

| Metric | Type | What it tells you |
|---|---|---|
| `itw_http_requests_total{method,route,status}` | counter | Request rate and error rate per route template |
| `itw_http_request_duration_seconds{method,route}` | histogram | API latency (p50/p95/p99) |
| `itw_http_requests_in_progress` | gauge | Concurrency |
| `itw_websocket_sessions_total` | counter | WebSocket sessions opened |
| `itw_websocket_connections` | gauge | Live WebSocket connections |
| `itw_hub_events_published` | gauge | Events fanned out to WebSocket clients |
| `itw_mqtt_connected` | gauge | 1 when the API's MQTT subscriber is connected |
| `itw_mqtt_connects` | gauge | Connections made so far (reconnect churn) |
| `itw_ingest_queue_depth` | gauge | Telemetry waiting to be written |
| `itw_ingest_<stat>_total` | gauge | Ingest counters (received, written, rejected, …) |
| `itw_machines_registered` | gauge | Machines known to ingest |
| `itw_worker_up{worker}` | gauge | 1 while a background worker loop is running |
| `itw_worker_restarts{worker}` | gauge | Times the supervisor restarted it |
| `itw_worker_last_success_age_seconds{worker}` | gauge | Time since its last successful cycle |
| `itw_ml_inference_seconds` | histogram | Prediction / health-assessment latency |
| `itw_llm_requests_total{model,outcome}` | counter | Copilot model calls by outcome |
| `itw_llm_tokens_total{model,kind}` | counter | Tokens used, input and output |
| `itw_llm_request_duration_seconds{model}` | histogram | Model call latency |

The background workers are:
- `ingest-writer` and `offline-watchdog`;
- `mqtt`;
- `predictions` and `alerts`;
- `analytics-rollups` and `analytics-recommendations`;
- `integrations` and `webhooks`.

Each runs under a supervisor. If a loop crashes or returns, the supervisor logs it, counts
it, and restarts it with exponential backoff (1 s up to 60 s).

## 4. Suggested alerts

These are starting points; tune them to real traffic once you have some.

| Condition | Suggested rule |
|---|---|
| API down | `/healthz` failing through the proxy for 2 minutes |
| Not ready | `/readyz` not 200 for 5 minutes |
| Server errors | 5xx share of `itw_http_requests_total` above 2 % for 10 minutes |
| Slow API | p95 of `itw_http_request_duration_seconds` above 1 s for 10 minutes |
| Stuck worker | `itw_worker_last_success_age_seconds` above 3 × its interval + 60 s |
| Crash-looping worker | `increase(itw_worker_restarts[15m]) > 3` |
| Telemetry stopped | `itw_mqtt_connected == 0` for 2 minutes, or `itw_ingest_queue_depth` rising for 5 minutes |
| Model calls failing | `itw_llm_requests_total{outcome!="ok"}` rising |
| Disk | Docker volume disk above 80 % (TimescaleDB grows with telemetry) |
| Backups | No new file in `BACKUP_DIR` for more than 26 hours |

## 5. Measured performance (local dev database)

These figures come from the development stack on a laptop (TimescaleDB 2.17, about
717,000 machine readings in 16 chunks). They show the order of magnitude, not a benchmark of
any server.

| Query | Cold cache | Warm cache |
|---|---|---|
| Readings history, 7 days in 5-minute buckets, one machine (~21,700 rows aggregated) | 555 ms | 30–53 ms |
| Raw readings, last 24 hours, one machine (up to 5,001 rows) | — | 9 ms |

Both queries use the hypertable's `(asset_id, time)` primary-key index. The other hot queries
were checked with `EXPLAIN ANALYZE`; sequential scans appeared only on tables with a handful of
rows. No index changes were needed.

The web bundle was also measured, as gzip first-load JavaScript. `/copilot` dropped from
363 KB to 96 KB once its chart library was loaded on demand. The 3D twin (three.js) was
already lazy-loaded. Other chart pages are about 326–367 KB.

## 6. Troubleshooting

| Symptom | Likely cause | What to check |
|---|---|---|
| API container stays `unhealthy` after a deploy | Schema not at head, or the database is unreachable | Read the `/readyz` report (section 2). Check the `api-init` logs: migrations run there. |
| API exits at start with "Refusing to start" | The production config guard found an unsafe setting | The log line lists each problem. Fix the env file. |
| `/metrics` returns 404 in staging/production | No `METRICS_TOKEN` set | Set it, then send it as a bearer token |
| No live telemetry in the UI | Broker credentials or ACLs | API log for MQTT connect errors; `itw_mqtt_connected`; the broker log (`docker compose … logs mqtt`) for `not authorised` |
| A device gets `not authorised` | Its username must equal the `{site}` topic segment | `infra/mosquitto/acl.prod` (pattern `industrialtwin/%u/+/telemetry`) |
| 413 responses | Body above `MAX_REQUEST_BYTES` (API, default 2 MB) or 5 MB (proxy) | Raise only if the use is legitimate |
| Many 429 responses on the public API | The API key's per-minute limit | Raise the key's limit, or make the client back off |
| A worker restarts repeatedly | Errors inside its loop | `last_error` in `/readyz`; the API log for "Worker … crashed" |
| Browser shows a certificate warning | `ACME_EMAIL` unset (Caddy's internal CA), or DNS not pointing at the server | `DEPLOYMENT.md` section on HTTPS; Caddy log |
| Login keeps failing with 429 | Login throttle (per email and per client IP) | Wait for the window to pass. Check `FORWARDED_ALLOW_IPS` so the real client IP is seen. |
| Slow pages after a long idle | Cold database cache (see section 5) | Usually goes away once the cache warms. If it persists, check disk I/O. |
