#!/usr/bin/env bash
set -euo pipefail

# Idempotent deployment script for TrustMemory on a single AWS EC2 Ubuntu host.
# Never prints secret values from .env.production and never runs `docker compose down -v`.
# Usage:
#   bash deploy/aws/deploy.sh <reviewed-full-40-character-commit-sha>

REF="${1:-}"
if [[ ! "${REF}" =~ ^[0-9a-f]{40}$ ]]; then
  echo "ERROR: Supply the reviewed PR commit's full 40-character SHA; branch names and defaults are not accepted." >&2
  exit 1
fi
APP_DIR="${TRUSTMEMORY_APP_DIR:-/srv/trustmemory/app}"
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-/srv/trustmemory/env/.env.production}"
DATA_DIR="${TRUSTMEMORY_DATA_DIR:-/srv/trustmemory/data}"
LOG_DIR="${TRUSTMEMORY_LOG_DIR:-/srv/trustmemory/logs}"
COMPOSE_FILE="${APP_DIR}/deploy/aws/compose.yaml"
LAST_GOOD_FILE="${LOG_DIR}/last_good_tag"
CURRENT_TAG_FILE="${LOG_DIR}/current_tag"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: Missing ${ENV_FILE}. Copy deploy/aws/.env.production.example to ${ENV_FILE}, edit it, and chmod 600." >&2
  exit 1
fi

PERMS="$(stat -c '%a' "${ENV_FILE}")"
if [[ "${PERMS}" != "600" && "${PERMS}" != "400" ]]; then
  echo "WARNING: ${ENV_FILE} permissions are ${PERMS}; tightening to 600."
  chmod 600 "${ENV_FILE}"
fi

# Validate required keys exist and are non-empty WITHOUT printing values.
require_var() {
  local key="$1"
  local line
  line="$(grep -E "^${key}=" "${ENV_FILE}" | head -n1 || true)"
  if [[ -z "${line}" ]]; then
    echo "ERROR: Required key ${key} is missing in ${ENV_FILE}." >&2
    exit 1
  fi
  local val="${line#*=}"
  if [[ -z "${val}" || "${val}" == replace-with-* ]]; then
    echo "ERROR: Required key ${key} is empty or still uses a placeholder in ${ENV_FILE}." >&2
    exit 1
  fi
}

require_var "DOMAIN"
require_var "ACME_EMAIL"
require_var "CORS_ORIGINS"
require_var "LLM_PROVIDER"
require_var "LLM_BASE_URL"
require_var "LLM_MODEL"
require_var "LLM_API_KEY"
require_var "MEMORY_API_KEYS"

# Enforce production safety flags (fail closed).
if grep -Eq '^MEMORY_API_AUTH_MODE=disabled' "${ENV_FILE}"; then
  echo "ERROR: MEMORY_API_AUTH_MODE=disabled is forbidden in production." >&2
  exit 1
fi
if grep -Eq '^ALLOW_SIMULATED_DEPENDENCIES=true' "${ENV_FILE}"; then
  echo "ERROR: ALLOW_SIMULATED_DEPENDENCIES=true is forbidden in production." >&2
  exit 1
fi

if [[ ! -d "${APP_DIR}/.git" ]]; then
  echo "ERROR: ${APP_DIR} is not a git repository. Clone TrustMemory into ${APP_DIR} first." >&2
  exit 1
fi

echo "[1/5] Fetching and checking out reviewed commit '${REF}' in ${APP_DIR}..."
cd "${APP_DIR}"
if [[ -n "$(git status --porcelain)" ]]; then
  echo "ERROR: Repository has local changes; resolve them before switching the release commit." >&2
  exit 1
fi
git fetch origin --tags --prune
if ! git cat-file -e "${REF}^{commit}"; then
  echo "ERROR: Reviewed commit is not available from the fetched repository." >&2
  exit 1
fi
git checkout --detach "${REF}"
if [[ "$(git rev-parse HEAD)" != "${REF}" ]]; then
  echo "ERROR: Checked-out commit does not match the approved SHA." >&2
  exit 1
fi

IMAGE_TAG="$(git rev-parse --short=12 HEAD)"
echo "Deploying commit: ${IMAGE_TAG}"

# Record previous tag for rollback before replacing running containers.
if [[ -f "${CURRENT_TAG_FILE}" ]]; then
  PREV_TAG="$(cat "${CURRENT_TAG_FILE}")"
  if [[ -n "${PREV_TAG}" && "${PREV_TAG}" != "${IMAGE_TAG}" ]]; then
    echo "${PREV_TAG}" | sudo tee "${LAST_GOOD_FILE}" >/dev/null 2>&1 || echo "${PREV_TAG}" > "${LAST_GOOD_FILE}"
  fi
fi

echo "[2/5] Ensuring persistent data directory ownership (UID/GID 10001)..."
if [[ "${EUID}" -eq 0 ]]; then
  mkdir -p "${DATA_DIR}/memory" "${DATA_DIR}/verification" "${DATA_DIR}/evaluation"
  chown -R 10001:10001 "${DATA_DIR}"
else
  sudo mkdir -p "${DATA_DIR}/memory" "${DATA_DIR}/verification" "${DATA_DIR}/evaluation"
  sudo chown -R 10001:10001 "${DATA_DIR}"
fi

echo "[3/5] Validating Compose configuration and building images (tag: ${IMAGE_TAG})..."
export TRUSTMEMORY_ENV_FILE="${ENV_FILE}"
export TRUSTMEMORY_DATA_DIR="${DATA_DIR}"
export TRUSTMEMORY_IMAGE_TAG="${IMAGE_TAG}"

# Compose parses the env file as data. Never source secrets/JSON as shell code.
python3 "${APP_DIR}/deploy/aws/validate_env.py" "${ENV_FILE}"
if grep -Eq '^DOMAIN=[a-zA-Z0-9-]+\.duckdns\.org$' "${ENV_FILE}"; then
  python3 "${APP_DIR}/deploy/aws/update_duckdns.py" "${ENV_FILE}"
fi

docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" config --quiet
# Avoid simultaneous Node/Python builds on a 2 GiB host.
export COMPOSE_PARALLEL_LIMIT=1
export COMPOSE_BAKE=false
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" build backend
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" build web

echo "[4/5] Starting TrustMemory services..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d --remove-orphans

echo "[5/5] Waiting for backend health inside container network..."
HEALTHY=0
for i in $(seq 1 30); do
  STATUS="$(docker inspect --format='{{.State.Health.Status}}' trustmemory-backend-1 2>/dev/null || echo "starting")"
  if [[ "${STATUS}" == "healthy" ]]; then
    HEALTHY=1
    break
  fi
  sleep 2
done

if [[ "${HEALTHY}" -ne 1 ]]; then
  echo "ERROR: Backend container did not reach healthy state. Check logs with: docker compose -f ${COMPOSE_FILE} logs backend" >&2
  exit 1
fi

echo "${IMAGE_TAG}" | sudo tee "${CURRENT_TAG_FILE}" >/dev/null 2>&1 || echo "${IMAGE_TAG}" > "${CURRENT_TAG_FILE}"
echo "Deployment complete (tag=${IMAGE_TAG}). Next step: bash deploy/aws/verify.sh"
