# Deployment (milestone 12)

How to run IndustrialTwin AI on a single Linux server (any VPS or cloud VM) with Docker
Compose, behind HTTPS. No particular hosting provider is assumed. Related documents:
[OPERATIONS.md](OPERATIONS.md) covers logs, metrics, health and troubleshooting.
[BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md) covers backups, restores and rollbacks.
[SECURITY.md](SECURITY.md) has the security review.

## 1. Environments

| | Development | Staging | Production |
|---|---|---|---|
| Compose files | `docker-compose.yml` | base + `deploy/docker-compose.prod.yml` | base + `deploy/docker-compose.prod.yml` |
| Env file | `.env` (from `.env.example`) | `deploy/.env.staging` (from `deploy/env.staging.example`) | `deploy/.env.production` (from `deploy/env.production.example`) |
| `ENVIRONMENT` | `development` | `staging` | `production` |
| Compose project (`-p`) | `industrialtwin` | `industrialtwin-staging` | `industrialtwin-prod` |
| Published ports | every service, for debugging | proxy only (80/443) | proxy only (80/443) |
| MQTT broker | anonymous | password + ACLs | password + ACLs |
| Simulator | on | optional (`COMPOSE_PROFILES=simulator`) | off unless enabled |
| Logs | text | JSON | JSON |
| API docs (`/docs`) | on | off | off |

Each environment has its own compose project, so it also gets its own volumes. Each also
needs its own database and its own secrets. Never copy production credentials to staging.
Running staging and production on separate servers is better still.

In `staging` and `production` the API refuses to start when a setting would knowingly expose
the deployment. That covers:
- `CORS_ORIGINS=*`
- `SESSION_COOKIE_SECURE=false`
- the webhook test switches
- an `INTEGRATIONS_SECRET_KEY` shorter than 32 characters
- a `METRICS_TOKEN` shorter than 24 characters

It logs a warning for plain-HTTP origins, a non-HTTPS `WEB_BASE_URL` and an MQTT connection
without a username.

## 2. Prerequisites

- A Linux server with 2 or more vCPUs, 4 GB or more of RAM (8 GB recommended once history
  grows) and an SSD. The disk needs room for the time-series data plus at least two backups.
- Docker Engine 24 or later with the Compose plugin v2.24 or later. The overlay uses
  `!reset` to remove published ports.
- A DNS name (`DOMAIN`) whose A/AAAA record points at the server, with ports 80 and 443 open.
  Caddy uses them to obtain and renew the TLS certificate automatically; set `ACME_EMAIL`
  for that. Everything else (5432, 6379, 1883, 8000, 3000) stays closed.
- `git`, `curl` and `openssl` on the server.

## 3. First deployment

```bash
git clone <repository> /opt/industrialtwin && cd /opt/industrialtwin
cp deploy/env.production.example deploy/.env.production
chmod 600 deploy/.env.production
```

Fill in `deploy/.env.production`. Generate each secret separately:

```bash
openssl rand -base64 36 | tr -d '/+=' | cut -c1-40
```

Create the broker users. They are written to `deploy/mosquitto/passwd`, which git ignores:

```bash
deploy/mosquitto/make-passwd.sh deploy/.env.production
```

Build, start and verify:

```bash
ENV_FILE=deploy/.env.production PROJECT=industrialtwin-prod scripts/deploy.sh
```

Create the first administrator. Its password is read from the environment and never logged:

```bash
docker compose -p industrialtwin-prod -f docker-compose.yml -f deploy/docker-compose.prod.yml \
  --env-file deploy/.env.production run --rm -e ITW_ADMIN_PASSWORD api \
  python -m app.scripts.create_admin --email admin@your-company.example --name "Ops Lead"
```

`scripts/deploy.sh` does the following, in order, and stops at the first failure:

1. Checks the env file and broker password file, and that the required variables are set.
   It never prints their values.
2. Renders the compose configuration.
3. Backs up the database, if one is already running.
4. Builds the images.
5. Starts the stack with `--wait`. `api-init` applies migrations before the API starts, and
   every service must become healthy.
6. Confirms that `https://DOMAIN/healthz` answers.

### Where things are served

Everything is on one origin (`https://DOMAIN`). Session cookies stay first-party, and CORS
only has to allow that origin.

| Path | Goes to |
|---|---|
| `/api/*` | API, including the live WebSocket `/api/v1/ws/live` |
| `/healthz` | API liveness |
| everything else | Web app |
| `/metrics`, `/readyz`, `/docs`, `/openapi.json` | Blocked at the proxy (404). Reach them on the internal network |

Caddy sets `X-Forwarded-For`. The API trusts it (`FORWARDED_ALLOW_IPS=*`) because only the
proxy can reach the API. Sign-in throttling and the API request log therefore see real
client addresses.

The proxy rejects request bodies over 5 MB. The API's own limit is `MAX_REQUEST_BYTES`
(2 MB by default) and returns 413.

### Staging or a test run without a public name

Set `DOMAIN=localhost` and leave `ACME_EMAIL` empty. Caddy then issues a certificate from its
internal CA, which browsers warn about. To avoid clashing with something else on the host, use other ports:
`HTTP_PORT=8080`, `HTTPS_PORT=8443` and `PUBLIC_PORT_SUFFIX=:8443`. For `scripts/deploy.sh`,
`CURL_INSECURE=1` accepts that certificate.

## 4. Environment variables

`.env.example` documents every variable for development. `deploy/env.production.example`
lists what production needs. These are the variables added in milestone 12:

| Variable | Default | Purpose |
|---|---|---|
| `LOG_FORMAT` | `json` outside development/test | `json` (one object per line) or `text` |
| `MAX_REQUEST_BYTES` | `2000000` | Largest request body; larger bodies get 413 before they are read |
| `METRICS_TOKEN` | (unset) | Bearer token for `GET /metrics`; without it `/metrics` is off in staging/production |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT_S` | 10 / 10 / 10 | Database connection pool per API process |
| `DB_STATEMENT_TIMEOUT_MS` | `0` (off) | Postgres statement timeout for API connections; 120000 is suggested for production |
| `LOGIN_MAX_FAILURES_PER_IP` | `30` | Failed sign-ins from one address (any accounts) before a lock-out |
| `CONNECTOR_ALLOW_PRIVATE_TARGETS` | on in dev/test, off otherwise | Whether connectors may reach private/loopback/link-local addresses |
| `INTEGRATIONS_CA_DIR` | (unset) | Directory of CA certificates that MQTT connectors may name in `tls_ca_file` |
| `FORWARDED_ALLOW_IPS` | (uvicorn: 127.0.0.1) | Proxies whose `X-Forwarded-For` is trusted (`*` in the production overlay) |
| `MQTT_API_USERNAME` / `MQTT_API_PASSWORD` | (unset) | The API's broker account; compose maps them to `MQTT_USERNAME`/`MQTT_PASSWORD` |
| `MQTT_SIM_USERNAME` / `MQTT_SIM_PASSWORD` | (unset) | The simulator's broker account |
| `GATEWAY_USERS` | (unset) | Plant gateway accounts for `make-passwd.sh`: `SITE-CODE:password ...` |
| `DOMAIN`, `ACME_EMAIL`, `HTTP_PORT`, `HTTPS_PORT`, `PUBLIC_PORT_SUFFIX` | | Reverse proxy and public URL |
| `DB_MEMORY_LIMIT`, `API_MEMORY_LIMIT`, `WEB_MEMORY_LIMIT` | 2g / 2g / 512m | Container memory limits |

An empty variable, such as `FOO=` or compose's `${FOO:-}`, now means "use the default"
instead of an empty value.

**Handling secrets.** Secrets live only in the env file on the server (mode 600) or in a
secret manager that writes it. The compose files contain no credentials. The API never
returns or logs secret values. Log lines go through a redaction filter that removes API keys,
bearer tokens, URL passwords and any field named like a secret. Connector credentials are
`ITW_SECRET_<ORG>_*` variables. Each organization may only use its own prefix
([INTEGRATIONS.md](INTEGRATIONS.md)). Add them to the env file and to the `api` service's
environment through a compose override.

## 5. Accepting device telemetry

The broker is not published by default. To accept telemetry from plant gateways:

1. Add a TLS listener to `infra/mosquitto/mosquitto.prod.conf`:

   ```
   listener 8883
   certfile /mosquitto/certs/fullchain.pem
   keyfile /mosquitto/certs/privkey.pem
   ```

   Mount the certificate directory into the `mqtt` service and publish only `8883:8883`.
2. Create one broker user per site, named after the site code (`GATEWAY_USERS`), and re-run
   `make-passwd.sh`. The ACL (`infra/mosquitto/acl.prod`) lets user `CHN-01` publish only to
   `industrialtwin/CHN-01/+/telemetry`. One site's gateway therefore cannot write another
   site's readings.
3. Restart the broker: `docker compose ... restart mqtt`.

Gateways that cannot speak this MQTT contract can push readings to the public API
(`POST /api/v1/public/telemetry` with a `telemetry:write` key) or be polled through an
OPC UA / external-MQTT connector ([INTEGRATIONS.md](INTEGRATIONS.md)).

## 6. CI/CD

`.github/workflows/ci.yml` runs on every push and pull request:

- **Checks per component.** Lint, format check, type check and tests for the shared library,
  simulator, API (against TimescaleDB), ML, web (including `next build`) and mobile.
- **API migrations.** The test session upgrades to head, downgrades to base and upgrades
  again. `alembic check` then confirms the models match the migrations.
- **Dependency audits.** `pip-audit` covers the API and ML environments and
  `npm audit --omit=dev --audit-level=high` covers the web app. Any finding fails the build.
- **Secret scan.** gitleaks scans the full history.
- **Deployment config.** The production compose file must render, shellcheck runs on the
  scripts, and Trivy scans the Dockerfiles and compose files for HIGH/CRITICAL
  misconfigurations.
- **Container images.** The API and web images are built and scanned with Trivy. A CRITICAL
  vulnerability with a fix available fails the build.
- **End-to-end.** The whole stack runs in Docker (`scripts/e2e_smoke.sh`).

`.github/dependabot.yml` opens weekly update PRs for pip, npm, Docker base images and
Actions.

`.github/workflows/deploy.yml` deploys over SSH, and only a commit whose CI run succeeded:

- A green CI run on `main` deploys to **staging**.
- **Production** is deployed by hand (`workflow_dispatch` with a full commit SHA). The
  workflow checks through the GitHub API that CI passed for that SHA. Add required reviewers
  to the `production` environment for an approval step.
- Nothing runs until the repository variable `DEPLOY_ENABLED=true` is set and each
  environment has these:
  - secrets: `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS` (the host
    key is pinned)
  - variables: `DEPLOY_PATH`, `DEPLOY_PROJECT`, `DEPLOY_ENV_FILE`
- On the server it checks out the SHA and runs `scripts/deploy.sh`.

## 7. Upgrades and rolling back

**Upgrading** means deploying a newer commit. `scripts/deploy.sh` takes a backup first, and
migrations run before the new API starts.

**Rolling back the application** (no schema change between the two versions): check out the
previous commit and run `scripts/deploy.sh` again.

**Rolling back across a migration** has two options:

1. *Downgrade.* Every migration has a downgrade, and CI exercises them. Stop the API, then
   run the following with the **newer** code still checked out:

   ```bash
   docker compose ... run --rm api-init alembic downgrade <previous revision>
   ```

   Then check out the older commit and deploy it. Downgrades drop the tables and columns
   added by the newer migration, together with their data.
2. *Restore.* Restore the pre-deploy backup into a new database and switch to it
   ([BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md)). Data written since the backup is
   lost, unless you copy it across first.

Readiness (`/readyz`) reports 503 when the database is not at the migration head the running
code expects. A half-finished rollback therefore shows up at once, instead of failing on the
first query.

## 8. Known limitations and operational requirements

- **One API process per deployment.** The live WebSocket hub, the background workers (alert
  engine, predictions, rollups, recommendations, connectors, webhooks), the sign-in throttle
  and the copilot limits all live in the API process. Running two API replicas would
  duplicate the background work and split the live streams. To scale out you would need to
  move the hub to Redis pub/sub and elect one worker leader. Neither is built. Scale
  vertically for now.
- **Redis** is provisioned and health-checked but not used for application state yet.
- **Single server.** There is no database replication or automatic failover. Recovery is
  restore-from-backup (RPO = backup interval). Take backups off the server
  ([BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md)).
- **TLS between containers** is not used. They share a private Docker network on one host.
  Use a private network and TLS if you spread services across hosts.
- **Content-Security-Policy** for the web app allows `'unsafe-inline'` scripts and styles,
  because Next.js injects inline bootstrap code. A nonce-based CSP would remove that.
- **OPC UA** connectors use security policy None ([INTEGRATIONS.md](INTEGRATIONS.md)).
- **The ML model volume** (`models`) is not in the database backup. Copy it separately, or
  retrain.
- Nothing in this repository has run against real plant hardware. Production load figures
  in [OPERATIONS.md](OPERATIONS.md) come from the simulator on one machine.
