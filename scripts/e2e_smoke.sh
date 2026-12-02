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

step "Historian: replay simulated run-to-failure lives through MQTT (3 per machine)"
docker compose --profile ml run --rm historian \
  python -m industrialtwin_sim.historian --lives 3 --max-life-hours 30 --seed 42 \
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

step "Web dashboard serves (monitoring, AI insights, anomalies, simulation lab)"
curl -fsS -o /dev/null "$WEB/monitoring" || fail "web /monitoring not reachable"
curl -fsS -o /dev/null "$WEB/insights" || fail "web /insights not reachable"
curl -fsS -o /dev/null "$WEB/anomalies" || fail "web /anomalies not reachable"
curl -fsS -o /dev/null "$WEB/simulation" || fail "web /simulation not reachable"

printf '\nE2E SMOKE TEST PASSED\n'
if [[ "${KEEP_STACK:-1}" == "0" ]]; then docker compose down -v; fi
