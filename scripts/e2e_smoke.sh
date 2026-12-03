#!/usr/bin/env bash
# End-to-end smoke test of the full Docker Compose stack.
#
#   simulator --MQTT--> Mosquitto --> API --> TimescaleDB
#                                      └--> dashboard API / web
#
# Requires: docker (compose v2), curl, python3. Uses a throwaway .env if none exists.
# Usage: scripts/e2e_smoke.sh            (leaves the stack running)
#        KEEP_STACK=0 scripts/e2e_smoke.sh  (tears it down afterwards, with volumes)
set -euo pipefail
cd "$(dirname "$0")/.."

API=${API:-http://localhost:8000}
WEB=${WEB:-http://localhost:3000}

TOKEN=""  # set after sign-in; every API call then carries it
# All requests go through this wrapper so they are signed in once a session exists.
curl() {
  if [[ -n "$TOKEN" ]]; then command curl -H "Authorization: Bearer $TOKEN" "$@"; else command curl "$@"; fi
}
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nFAIL: %s\n' "$*" >&2; docker compose ps >&2; docker compose logs --tail 80 >&2; exit 1; }

# Poll until a Python expression over the JSON at $1 is true, for up to $3 seconds.
wait_for() {
  local url=$1 expr=$2 timeout=$3 start=$SECONDS
  until curl -fsS "$url" 2>/dev/null | json "$expr" 2>/dev/null | grep -qx True; do
    (( SECONDS - start > timeout )) && fail "timed out waiting for: $expr  ($url)"
    sleep 2
  done
}

if [[ ! -f .env ]]; then
  step "Creating throwaway .env with a random database password"
  sed "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(python3 -c 'import secrets;print(secrets.token_hex(16))')/" \
    .env.example > .env
fi

step "Starting the stack (build + wait for health checks)"
docker compose up -d --build --wait --wait-timeout 300 || fail "stack did not become healthy"

step "API health: postgres, redis and mqtt all ok"
wait_for "$API/api/v1/health" "all(x['status']=='ok' for x in d['dependencies'])" 60

step "Sign-in required: the API refuses requests without a session (milestone 8)"
code=$(curl -s -o /dev/null -w '%{http_code}' "$API/api/v1/machines")
[[ "$code" == "401" ]] || fail "unauthenticated GET /machines returned $code, expected 401"

step "Creating a run-specific organization admin and signing in"
STAMP=$(date +%s)
ADMIN_EMAIL="e2e.admin.$STAMP@example.com"
ADMIN_PW=$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')
ITW_ADMIN_PASSWORD="$ADMIN_PW" docker compose exec -T -e ITW_ADMIN_PASSWORD api \
  python -m app.scripts.create_admin --email "$ADMIN_EMAIL" --name "E2E Admin" >/dev/null \
  || fail "create_admin failed"
login() {  # email password -> session token
  python3 -c 'import json,sys; print(json.dumps({"email": sys.argv[1], "password": sys.argv[2], "issue_token": True}))' "$1" "$2" \
    | command curl -fsS -X POST "$API/api/v1/auth/login" -H 'content-type: application/json' -d @- \
    | json "d['token']"
}
TOKEN=$(login "$ADMIN_EMAIL" "$ADMIN_PW") || fail "admin sign-in failed"
curl -fsS "$API/api/v1/auth/me" | json "d['user']['role']" | grep -qx org_admin || fail "/auth/me is not the admin"

step "Fleet registered: 10 machines"
wait_for "$API/api/v1/machines" "d['total']==10" 30

step "Telemetry flowing: MQTT -> API -> database (all 10 machines reporting)"
wait_for "$API/api/v1/dashboard/overview" \
  "d['operational_machines']==10 and d['ingest']['stored']>=30 and d['ingest']['mqtt_connected']" 90
curl -fsS "$API/api/v1/dashboard/overview" | json "d['ingest']"

step "Readings stored for PMP-101"
PMP=$(curl -fsS "$API/api/v1/machines?limit=100" | json "next(m['id'] for m in d['items'] if m['machine_id']=='PMP-101')")
curl -fsS "$API/api/v1/machines/$PMP/readings" | json "d['count']" | python3 -c "import sys; n=int(sys.stdin.read()); assert n>0, n; print(n, 'readings')"

step "Simulator control: inject a sudden pressure drop on PMP-101"
curl -fsS -X POST "$API/api/v1/simulator/machines/PMP-101/scenario" \
  -H 'content-type: application/json' -d '{"scenario":"pressure_drop"}' >/dev/null \
  || fail "scenario command was not acknowledged"
wait_for "$API/api/v1/machines/$PMP" "d['state'] in ('warning','critical')" 60
curl -fsS "$API/api/v1/machines/$PMP" | json "(d['state'], d['reasons'][:1])"

step "Reset PMP-101 and confirm it recovers"
curl -fsS -X POST "$API/api/v1/simulator/machines/PMP-101/reset" >/dev/null || fail "reset failed"
wait_for "$API/api/v1/machines/$PMP" "d['state'] in ('normal','degraded')" 60

step "API restart loses no readings (persistent MQTT session; broker queues QoS 1)"
docker compose restart api >/dev/null
wait_for "$API/api/v1/health" "all(x['status']=='ok' for x in d['dependencies'])" 90
sleep 5
MTR=$(curl -fsS "$API/api/v1/machines?limit=100" | json "next(m['id'] for m in d['items'] if m['machine_id']=='MTR-201')")
curl -fsS "$API/api/v1/machines/$MTR/readings" | python3 -c "
import json, sys
from datetime import datetime
r = json.load(sys.stdin)['readings'][-120:]
t = [datetime.fromisoformat(p['time']) for p in r]
gap = max((b - a).total_seconds() for a, b in zip(t, t[1:]))
print(f'{len(t)} readings, largest gap {gap:.1f}s')
assert gap < 3, f'readings were lost across the API restart (gap {gap:.1f}s)'
" || fail "telemetry gap across API restart"

step "Predictive maintenance: before training, no model is loaded and predicting is refused"
curl -fsS "$API/api/v1/models/current" | json "d['available']" | grep -qx False \
  || fail "a model is loaded before any training"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API/api/v1/predictions/run")
[[ "$code" == "503" ]] || fail "POST /predictions/run without a model returned $code, expected 503"

# 4 lives per machine is the minimum the trainer's split needs (test, validation, train).
# With 3, training only succeeded when ingestion happened to drop readings and the gaps
# split lives into more pieces.
step "Historian: replay simulated run-to-failure lives through MQTT (4 per machine)"
docker compose --profile ml run --rm historian \
  python -m industrialtwin_sim.historian --lives 4 --max-life-hours 30 --seed 42 \
  || fail "historian failed"
sleep 10 # let the API flush its ingest queue

step "Trainer: train and evaluate Random Forest / XGBoost / Gradient Boosting"
docker compose --profile ml run --rm trainer || fail "training failed"

step "API loads the trained model (shared volume) and reports its evaluation"
wait_for "$API/api/v1/models/current" "d['available']" 60 || fail "API did not load the model"
curl -fsS "$API/api/v1/models/current" | json "sorted(d['metadata']['tasks'])"
curl -fsS "$API/api/v1/models/current" \
  | json "{k: v['test']['selected'] for k, v in d['metadata']['tasks'].items()}"

step "Model registry: the first training became the champion, and it is what the API serves"
curl -fsS "$API/api/v1/models" | json "d['champion'] is not None and d['champion'] == d['served']" \
  | grep -qx True || fail "champion missing or not served"
curl -fsS "$API/api/v1/models" | json "[(v['version'], v['status']) for v in d['versions']]"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API/api/v1/models/rollback" \
  -H 'content-type: application/json' -d '{"reason": "e2e: nothing to roll back to"}')
[[ "$code" == "409" ]] || fail "rollback without a previous champion returned $code, expected 409"

step "Anomaly intelligence: layer loaded, endpoints answer"
curl -fsS "$API/api/v1/anomalies/summary" | json "d['layer_available']" | grep -qx True \
  || fail "served model has no anomaly layer"
curl -fsS "$API/api/v1/models/current" | json "sorted(d['metadata']['anomaly']['evaluation']['detection'])"
curl -fsS -o /dev/null "$API/api/v1/anomalies" || fail "GET /anomalies failed"
curl -fsS -o /dev/null "$API/api/v1/anomalies/latest" || fail "GET /anomalies/latest failed"
curl -fsS -o /dev/null "$API/api/v1/drift/events" || fail "GET /drift/events failed"

step "Simulation lab: parameters, what-if, optimisation (simulated; no machine control)"
MID=$(curl -fsS "$API/api/v1/machines?limit=100" \
  | json "next(m['id'] for m in d['items'] if m['machine_id']=='CMP-302')")
curl -fsS "$API/api/v1/simulations/machines/$MID/parameters" \
  | json "d['simulated'] and d['physical_control']=='disabled' and d['model_available']" \
  | grep -qx True || fail "simulation parameters missing or model not used"
curl -fsS -X POST "$API/api/v1/simulations/what-if" -H 'content-type: application/json' \
  -d "{\"machine_id\": \"$MID\", \"modified\": {\"load_pct\": 80, \"speed_pct\": 60}, \"horizon_min\": 60}" \
  | json "len(d['result']['modified']['series'])==60 and d['result']['model_outlook']['modified']['available']" \
  | grep -qx True || fail "what-if failed or did not use the failure-risk model"
curl -fsS "$API/api/v1/simulations/machines/$MID/recommendations" \
  | json "(d['items'][0]['kind'], d['items'][0]['actions'], d['weighted_gain_pct'])" \
  || fail "recommendations failed"

step "RL trainer: train a short PPO agent for one machine and serve it"
docker compose --profile ml run --rm -e RL_MACHINES=PMP-101 rl-trainer \
  sh -c 'python -m industrialtwin_ml.twin.rl --fleet /fleet/fleet.json --out /models/rl --machines $RL_MACHINES --timesteps 4000 --eval-episodes 3' \
  || fail "RL training failed"
PMP=$(curl -fsS "$API/api/v1/machines?limit=100" \
  | json "next(m['id'] for m in d['items'] if m['machine_id']=='PMP-101')")
curl -fsS -X POST "$API/api/v1/simulations/machines/$PMP/rl/episode?seed=1" \
  | json "sorted(d['report']['runs'])==['demand_following','nominal','rl']" \
  | grep -qx True || fail "RL episode failed"

step "Operations: alert engine, incident lifecycle, work order, notifications (milestone 7)"
curl -fsS -X POST "$API/api/v1/alerts/evaluate" | json "sorted(d)" || fail "alert evaluation failed"
curl -fsS "$API/api/v1/operations/summary" \
  | json "(d['active_alerts_total'], d['engine_last_run_at'] is not None)" || fail "summary failed"
post() {  # POST JSON as the current $TOKEN
  curl -fsS -X POST "$API/api/v1/$1" -H 'content-type: application/json' -d "$2"
}
ADMIN_TOKEN=$TOKEN
SITE=$(curl -fsS "$API/api/v1/sites" | json "d['items'][0]['id']") || fail "GET /sites failed"
# Invite a person to the site and accept the one-time link; prints "<user id> <session token>".
invite() {  # name email role
  local res link pw
  res=$(post users/invitations "{\"name\": \"$1\", \"email\": \"$2\", \"role\": \"$3\", \"site_ids\": [\"$SITE\"]}") \
    || fail "invitation for $3 failed"
  link=$(printf '%s' "$res" | json "d['invitation_url'].split('token=')[1]")
  pw=$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')
  python3 -c 'import json,sys; print(json.dumps({"token": sys.argv[1], "password": sys.argv[2], "issue_token": True}))' "$link" "$pw" \
    | command curl -fsS -X POST "$API/api/v1/auth/invitations/accept" -H 'content-type: application/json' -d @- \
    | json "d['user']['id'] + ' ' + d['token']"
}
read -r _MGR MGR_TOKEN < <(invite "E2E Manager" "e2e.mgr.$STAMP@example.com" site_manager)
read -r TECH TECH_TOKEN < <(invite "E2E Tech" "e2e.tech.$STAMP@example.com" maintenance_engineer)
read -r _VIEWER VIEWER_TOKEN < <(invite "E2E Viewer" "e2e.viewer.$STAMP@example.com" viewer)
[[ -n "$MGR_TOKEN" && -n "$TECH_TOKEN" && -n "$VIEWER_TOKEN" ]] || fail "accepting invitations failed"
TOKEN=$VIEWER_TOKEN
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API/api/v1/incidents" \
  -H 'content-type: application/json' -d "{\"asset_id\": \"$MID\", \"title\": \"not allowed\", \"severity\": \"warning\"}")
[[ "$code" == "403" ]] || fail "a viewer opening an incident returned $code, expected 403"
TOKEN=$MGR_TOKEN
INC=$(post incidents "{\"asset_id\": \"$MID\", \"title\": \"E2E incident\", \"severity\": \"warning\", \"assignee_id\": \"$TECH\"}" \
  | json "d['id']") || fail "incident create failed"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API/api/v1/incidents/$INC/status" \
  -H 'content-type: application/json' -d '{"status": "closed"}')
[[ "$code" == "409" ]] || fail "closing an open incident returned $code, expected 409"
post "incidents/$INC/status" '{"status": "investigating"}' >/dev/null || fail "investigate failed"
post "incidents/$INC/status" '{"status": "resolved", "resolution": "e2e"}' >/dev/null || fail "resolve failed"
post "incidents/$INC/status" '{"status": "closed"}' | json "[e['kind'] for e in d['events']]" \
  || fail "close failed"
WO=$(post work-orders "{\"asset_id\": \"$MID\", \"title\": \"E2E work order\", \"issue\": \"e2e\", \"recommended_action\": \"e2e\", \"assignee_id\": \"$TECH\"}" \
  | json "d['id']") || fail "work order create failed"
post "work-orders/$WO/status" '{"status": "in_progress"}' >/dev/null || fail "start failed"
post "work-orders/$WO/status" '{"status": "completed", "completion_notes": "e2e"}' \
  | json "d['status']" | grep -qx completed || fail "work order not completed"
TOKEN=$TECH_TOKEN
curl -fsS "$API/api/v1/notifications/unread-count" \
  | json "d['unread'] >= 2 and d['channels'] == ['in_app']" | grep -qx True \
  || fail "technician was not notified in-app"
curl -fsS "$API/api/v1/operations/machines/$MID/timeline" | json "d['total'] >= 4" | grep -qx True \
  || fail "machine timeline missing entries"

step "Fleet overview and audit log (milestone 8)"
TOKEN=$ADMIN_TOKEN
curl -fsS "$API/api/v1/fleet/overview" \
  | json "d['totals']['machines'] == 10 and 'operational_efficiency' in [u['metric'] for u in d['unavailable']]" \
  | grep -qx True || fail "fleet overview wrong"
curl -fsS "$API/api/v1/audit?q=e2e.tech.$STAMP&limit=100" \
  | json "{'user.invited', 'user.invitation_accepted'} <= {a['action'] for a in d['items']}" | grep -qx True \
  || fail "invitation not in the audit log"

step "Analytics: rollups, energy, operations, recommendations, report (milestone 9)"
# The rollup job runs every ANALYTICS_INTERVAL_S (60 s by default); wait for its first run.
for _ in $(seq 1 30); do
  curl -fsS "$API/api/v1/analytics/status" | json "d['machines_with_data'] > 0" | grep -qx True && break
  sleep 5
done
curl -fsS "$API/api/v1/analytics/status" | json "(d['machines_with_data'], d['data_through'])" \
  || fail "analytics status failed"
curl -fsS "$API/api/v1/analytics/energy?site_id=$SITE" \
  | json "d['totals']['energy_kwh'] is not None and d['totals']['data_source'] in ('simulated', 'mixed', 'measured')" \
  | grep -qx True || fail "energy analytics returned no energy"
curl -fsS "$API/api/v1/analytics/operations?site_id=$SITE" \
  | json "d['totals']['availability_pct'] is not None" | grep -qx True || fail "operations analytics failed"
curl -fsS "$API/api/v1/analytics/report.csv?site_id=$SITE" | sed -n 1p \
  | grep -q '^section,level,period_start' || fail "report CSV header wrong"
TOKEN=$VIEWER_TOKEN
curl -fsS -o /dev/null "$API/api/v1/analytics/recommendations" || fail "viewer cannot read recommendations"
code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "$API/api/v1/analytics/recommendations/generate")
[[ "$code" == "403" ]] || fail "a viewer generating recommendations returned $code, expected 403"
TOKEN=$MGR_TOKEN
post analytics/recommendations/generate '{}' | json "sorted(d)" || fail "recommendation generation failed"
TOKEN=$ADMIN_TOKEN

step "Web dashboard serves (monitoring, AI insights, anomalies, simulation lab, operations, maintenance, analytics)"
curl -fsS -o /dev/null "$WEB/monitoring" || fail "web /monitoring not reachable"
curl -fsS -o /dev/null "$WEB/insights" || fail "web /insights not reachable"
curl -fsS -o /dev/null "$WEB/anomalies" || fail "web /anomalies not reachable"
curl -fsS -o /dev/null "$WEB/simulation" || fail "web /simulation not reachable"
curl -fsS -o /dev/null "$WEB/operations" || fail "web /operations not reachable"
curl -fsS -o /dev/null "$WEB/maintenance" || fail "web /maintenance not reachable"
curl -fsS -o /dev/null "$WEB/fleet" || fail "web /fleet not reachable"
curl -fsS -o /dev/null "$WEB/analytics" || fail "web /analytics not reachable"
curl -fsS -o /dev/null "$WEB/analytics/report" || fail "web /analytics/report not reachable"
curl -fsS -o /dev/null "$WEB/settings" || fail "web /settings not reachable"
curl -fsS -o /dev/null "$WEB/login" || fail "web /login not reachable"

printf '\nE2E SMOKE TEST PASSED\n'
if [[ "${KEEP_STACK:-1}" == "0" ]]; then docker compose down -v; fi
