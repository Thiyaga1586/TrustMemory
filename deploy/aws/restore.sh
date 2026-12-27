#!/usr/bin/env bash
set -euo pipefail

# Safe restore script for TrustMemory SQLite backups.
# Usage:
#   bash deploy/aws/restore.sh /srv/trustmemory/backups/trustmemory-backup-YYYYMMDDTHHMMSSZ.tar.gz

if [[ $# -ne 1 ]]; then
  echo "Usage: bash deploy/aws/restore.sh <path-to-backup.tar.gz>" >&2
  exit 1
fi

ARCHIVE="$1"
CHECKSUM_FILE="${ARCHIVE}.sha256"
APP_DIR="${TRUSTMEMORY_APP_DIR:-/srv/trustmemory/app}"
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-/srv/trustmemory/env/.env.production}"
DATA_DIR="${TRUSTMEMORY_DATA_DIR:-/srv/trustmemory/data}"
BACKUP_DIR="${TRUSTMEMORY_BACKUP_DIR:-/srv/trustmemory/backups}"
COMPOSE_FILE="${APP_DIR}/deploy/aws/compose.yaml"

if [[ ! -f "${ARCHIVE}" ]]; then
  echo "ERROR: Backup archive not found: ${ARCHIVE}" >&2
  exit 1
fi

if [[ -f "${CHECKSUM_FILE}" ]]; then
  echo "[1/6] Verifying SHA-256 checksum..."
  (cd "$(dirname "${ARCHIVE}")" && sha256sum -c "$(basename "${CHECKSUM_FILE}")")
else
  echo "WARNING: No .sha256 file found next to ${ARCHIVE}; proceeding without checksum verification."
fi

read -r -p "Type RESTORE TRUSTMEMORY to replace ${DATA_DIR} from $(basename "${ARCHIVE}"): " CONFIRM
if [[ "${CONFIRM}" != "RESTORE TRUSTMEMORY" ]]; then
  echo "Aborted."
  exit 1
fi

echo "[2/6] Taking safety backup of current data before restore..."
bash "${APP_DIR}/deploy/aws/backup.sh" || echo "WARNING: Pre-restore backup failed (continuing only because user confirmed)."

echo "[3/6] Stopping backend container to release SQLite handles..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" stop backend

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
PREV_DIR="${BACKUP_DIR}/pre-restore-data-${STAMP}"

echo "[4/6] Moving current data to ${PREV_DIR} and extracting archive..."
if [[ "${EUID}" -eq 0 ]]; then
  mv "${DATA_DIR}" "${PREV_DIR}"
  mkdir -p "${DATA_DIR}"
  tar -xzf "${ARCHIVE}" -C "${DATA_DIR}"
  chown -R 10001:10001 "${DATA_DIR}"
  chmod 0750 "${DATA_DIR}"
else
  sudo mv "${DATA_DIR}" "${PREV_DIR}"
  sudo mkdir -p "${DATA_DIR}"
  sudo tar -xzf "${ARCHIVE}" -C "${DATA_DIR}"
  sudo chown -R 10001:10001 "${DATA_DIR}"
  sudo chmod 0750 "${DATA_DIR}"
fi

echo "[5/6] Starting TrustMemory services..."
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d

echo "[6/6] Verifying backend health..."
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
  echo "ERROR: Backend did not become healthy after restore. Previous data is preserved at ${PREV_DIR}." >&2
  exit 1
fi

echo "Restore complete. Previous data retained at ${PREV_DIR}."
