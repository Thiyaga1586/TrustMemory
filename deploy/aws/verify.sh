#!/usr/bin/env bash
set -euo pipefail

# Post-deployment verification checks for TrustMemory AWS EC2 production.
# Never prints secrets from .env.production.

APP_DIR="${TRUSTMEMORY_APP_DIR:-/srv/trustmemory/app}"
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-/srv/trustmemory/env/.env.production}"
COMPOSE_FILE="${APP_DIR}/deploy/aws/compose.yaml"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: Missing ${ENV_FILE}." >&2
  exit 1
fi

DOMAIN="$(grep -E '^DOMAIN=' "${ENV_FILE}" | head -n1 | cut -d= -f2-)"
if [[ -z "${DOMAIN}" ]]; then
  echo "ERROR: DOMAIN is empty in ${ENV_FILE}." >&2
  exit 1
fi

PASS=0
FAIL=0
check() {
  local label="$1"
  shift
  if "$@"; then
    echo "PASS: ${label}"
    PASS=$((PASS + 1))
  else
    echo "FAIL: ${label}" >&2
    FAIL=$((FAIL + 1))
  fi
}

echo "=== TrustMemory Deployment Verification (${DOMAIN}) ==="

check "Compose services running" bash -c "docker compose -f '${COMPOSE_FILE}' --env-file '${ENV_FILE}' ps --status running | grep -q backend"
check "Backend container healthy" bash -c "[[ \$(docker inspect --format='{{.State.Health.Status}}' trustmemory-backend-1) == 'healthy' ]]"
check "Port 8000 is NOT published to host" bash -c "! docker port trustmemory-backend-1 8000/tcp >/dev/null 2>&1"

check "HTTP redirects to HTTPS (301/308)" bash -c "code=\$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 'http://${DOMAIN}/health'); [[ \$code == 301 || \$code == 308 ]]"

HEALTH_JSON="$(curl -fsS --max-time 15 "https://${DOMAIN}/health" || true)"
check "HTTPS /health returns ok" bash -c "echo '${HEALTH_JSON}' | jq -e '.status == \"ok\" and .simulated_dependencies == false' >/dev/null"

DEPS_JSON="$(curl -fsS --max-time 15 "https://${DOMAIN}/api/v1/dependencies" || true)"
check "HTTPS /api/v1/dependencies reports simulated=false" bash -c "echo '${DEPS_JSON}' | jq -e '.simulated == false' >/dev/null"

check "Backend OpenAPI exposes 6 /api/v1/transfer/* routes" bash -c "docker compose -f '${COMPOSE_FILE}' --env-file '${ENV_FILE}' exec -T backend python -c \"import json, urllib.request; s=json.loads(urllib.request.urlopen('http://127.0.0.1:8000/openapi.json', timeout=5).read()); t=[p for p in s['paths'] if p.startswith('/api/v1/transfer')]; assert len(t)==6, t\""

for page in "/" "/knowledge.html" "/conflicts.html"; do
  check "Frontend page reachable: ${page}" bash -c "code=\$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 'https://${DOMAIN}${page}'); [[ \$code == 200 ]]"
done

check "Unauthenticated /api/v1/memory/status returns 401" bash -c "code=\$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 'https://${DOMAIN}/api/v1/memory/status'); [[ \$code == 401 ]]"
check "Unauthenticated /api/v1/transfer/decisions returns 401" bash -c "code=\$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 'https://${DOMAIN}/api/v1/transfer/decisions'); [[ \$code == 401 ]]"
check "Unauthenticated /api/v1/agents/agent_beta/disable returns 401" bash -c "code=\$(curl -s -X POST -o /dev/null -w '%{http_code}' --max-time 10 'https://${DOMAIN}/api/v1/agents/agent_beta/disable'); [[ \$code == 401 ]]"

check "TLS certificate valid (not expired)" bash -c "echo | openssl s_client -servername '${DOMAIN}' -connect '${DOMAIN}:443' 2>/dev/null | openssl x509 -noout -checkend 86400 >/dev/null"

echo "=== Disk & Memory Headroom ==="
df -h /srv/trustmemory/data / | sed 's/^/  /'
free -h | sed 's/^/  /'

echo "=== Summary: PASS=${PASS} FAIL=${FAIL} ==="
if [[ "${FAIL}" -gt 0 ]]; then
  exit 1
fi
