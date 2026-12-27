#!/usr/bin/env bash
set -euo pipefail

# Roll back TrustMemory containers to a previous Docker image tag.
# Never destroys SQLite volumes or host data under /srv/trustmemory/data.
# Usage:
#   bash deploy/aws/rollback.sh [image-tag]

APP_DIR="${TRUSTMEMORY_APP_DIR:-/srv/trustmemory/app}"
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-/srv/trustmemory/env/.env.production}"
DATA_DIR="${TRUSTMEMORY_DATA_DIR:-/srv/trustmemory/data}"
LOG_DIR="${TRUSTMEMORY_LOG_DIR:-/srv/trustmemory/logs}"
COMPOSE_FILE="${APP_DIR}/deploy/aws/compose.yaml"
LAST_GOOD_FILE="${LOG_DIR}/last_good_tag"
CURRENT_TAG_FILE="${LOG_DIR}/current_tag"

TARGET_TAG="${1:-}"
if [[ -z "${TARGET_TAG}" && -f "${LAST_GOOD_FILE}" ]]; then
  TARGET_TAG="$(cat "${LAST_GOOD_FILE}")"
fi

if [[ -z "${TARGET_TAG}" ]]; then
  echo "ERROR: No target tag supplied and ${LAST_GOOD_FILE} does not exist." >&2
  echo "Available local backend tags:" >&2
  docker images trustmemory-backend --format "  {{.Tag}} ({{.CreatedSince}})" >&2 || true
  exit 1
fi

if ! docker image inspect "trustmemory-backend:${TARGET_TAG}" >/dev/null 2>&1; then
  echo "ERROR: Local image trustmemory-backend:${TARGET_TAG} not found." >&2
  exit 1
fi
if ! docker image inspect "trustmemory-web:${TARGET_TAG}" >/dev/null 2>&1; then
  echo "ERROR: Local image trustmemory-web:${TARGET_TAG} not found." >&2
  exit 1
fi

echo "Taking safety backup before rollback to tag '${TARGET_TAG}'..."
bash "${APP_DIR}/deploy/aws/backup.sh"

export TRUSTMEMORY_ENV_FILE="${ENV_FILE}"
export TRUSTMEMORY_DATA_DIR="${DATA_DIR}"
export TRUSTMEMORY_IMAGE_TAG="${TARGET_TAG}"

set -a
# shellcheck disable=SC1090
source "${ENV_FILE}"
set +a

echo "Switching running services to tag '${TARGET_TAG}' (no rebuild, data preserved)..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d --no-build --remove-orphans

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
  echo "ERROR: Rollback container did not become healthy. Check logs." >&2
  exit 1
fi

echo "${TARGET_TAG}" | sudo tee "${CURRENT_TAG_FILE}" >/dev/null 2>&1 || echo "${TARGET_TAG}" > "${CURRENT_TAG_FILE}"
echo "Rollback complete (running tag=${TARGET_TAG}). Run bash deploy/aws/verify.sh to confirm."
