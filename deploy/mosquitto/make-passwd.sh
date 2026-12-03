#!/usr/bin/env bash
# Create the broker's password file (deploy/mosquitto/passwd) from an env file, without
# printing any password. Re-run after changing a password, then restart the mqtt service.
#
#   deploy/mosquitto/make-passwd.sh deploy/.env.production
#
# Reads MQTT_API_USERNAME/MQTT_API_PASSWORD, MQTT_SIM_USERNAME/MQTT_SIM_PASSWORD and,
# optionally, GATEWAY_USERS="SITE-CODE:password SITE-CODE-2:password" for plant gateways.
set -euo pipefail

env_file="${1:?usage: $0 <env file>}"
here="$(cd "$(dirname "$0")" && pwd)"
out="$here/passwd"
image="eclipse-mosquitto:2.0.20"
docker="${DOCKER:-docker}"

set -a
# shellcheck disable=SC1090
. "$env_file"
set +a

: "${MQTT_API_USERNAME:?set MQTT_API_USERNAME in $env_file}"
: "${MQTT_API_PASSWORD:?set MQTT_API_PASSWORD in $env_file}"

umask 077
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
: > "$tmp/passwd"

add() {
  # -b takes the password as an argument inside a throwaway container; nothing is echoed.
  "$docker" run --rm -v "$tmp:/work" "$image" mosquitto_passwd -b /work/passwd "$1" "$2" >/dev/null
}

add "$MQTT_API_USERNAME" "$MQTT_API_PASSWORD"
if [ -n "${MQTT_SIM_USERNAME:-}" ] && [ -n "${MQTT_SIM_PASSWORD:-}" ]; then
  add "$MQTT_SIM_USERNAME" "$MQTT_SIM_PASSWORD"
fi
for entry in ${GATEWAY_USERS:-}; do
  add "${entry%%:*}" "${entry#*:}"
done

mv "$tmp/passwd" "$out"
# The broker runs as uid 1883 inside its container and must be able to read the file.
chmod 644 "$out"
echo "Wrote $out ($(wc -l < "$out" | tr -d ' ') user(s))."
