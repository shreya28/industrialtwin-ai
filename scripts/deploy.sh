#!/usr/bin/env bash
# Deploy (or update) IndustrialTwin AI on a single server with docker compose.
# Run on the server, in a checkout of the commit to deploy:
#
#   ENV_FILE=deploy/.env.production PROJECT=industrialtwin-prod scripts/deploy.sh
#
# Steps: check prerequisites → back up the database (when it already exists) → build images
# → start/upgrade (api-init applies migrations before the API starts) → wait until the API is
# ready and the site answers over HTTPS. It stops at the first failure; nothing is deleted.
# Rolling back: docs/DEPLOYMENT.md, "Rolling back".
set -euo pipefail

cd "$(dirname "$0")/.."
ENV_FILE="${ENV_FILE:-deploy/.env.production}"
PROJECT="${PROJECT:-industrialtwin-prod}"
COMPOSE="docker compose -p $PROJECT -f docker-compose.yml -f deploy/docker-compose.prod.yml --env-file $ENV_FILE"
export COMPOSE
BACKUP_DIR="${BACKUP_DIR:-backups}"
export BACKUP_DIR

[ -f "$ENV_FILE" ] || { echo "Missing $ENV_FILE (copy deploy/env.production.example)" >&2; exit 1; }
[ -f deploy/mosquitto/passwd ] || {
  echo "Missing deploy/mosquitto/passwd: run deploy/mosquitto/make-passwd.sh $ENV_FILE" >&2
  exit 1
}
# Read one value from the env file without exporting or printing the others.
env_value() {
  # shellcheck source=/dev/null
  (set -a; . "$ENV_FILE"; set +a; eval "printf %s \"\${$1:-}\"")
}
# Required values must be present (checked without printing them).
for var in DOMAIN POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB MQTT_API_USERNAME MQTT_API_PASSWORD; do
  [ -n "$(env_value "$var")" ] || { echo "$var is not set in $ENV_FILE" >&2; exit 1; }
done
domain="$(env_value DOMAIN)"
port_suffix="$(env_value PUBLIC_PORT_SUFFIX)"

$COMPOSE config --quiet
echo "Deploying $(git rev-parse --short HEAD 2>/dev/null || echo 'working tree') as $PROJECT"

if [ -n "$($COMPOSE ps -q db 2>/dev/null)" ]; then
  echo "== Pre-deploy backup"
  scripts/backup_db.sh
fi

echo "== Build"
$COMPOSE build

echo "== Start (migrations run first in api-init)"
$COMPOSE up -d --wait --wait-timeout 300

echo "== Check https://$domain$port_suffix"
for _ in $(seq 1 30); do
  if curl -fsS --max-time 5 ${CURL_INSECURE:+-k} "https://$domain$port_suffix/healthz" >/dev/null 2>&1; then
    $COMPOSE ps
    echo "Deployed and answering on https://$domain$port_suffix"
    exit 0
  fi
  sleep 2
done
echo "The stack started but https://$domain$port_suffix/healthz does not answer." >&2
echo "Check: $COMPOSE logs proxy api" >&2
exit 1
