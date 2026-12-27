#!/usr/bin/env bash
set -euo pipefail

# Safe shutdown / cleanup script for TrustMemory containers.
# Preserves /srv/trustmemory/data and backups by default.
# Never executes `docker compose down -v`.
# Usage:
#   bash deploy/aws/cleanup.sh
#   bash deploy/aws/cleanup.sh --purge-data

PURGE_DATA=0
if [[ "${1:-}" == "--purge-data" ]]; then
  PURGE_DATA=1
fi

APP_DIR="${TRUSTMEMORY_APP_DIR:-/srv/trustmemory/app}"
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-/srv/trustmemory/env/.env.production}"
DATA_DIR="${TRUSTMEMORY_DATA_DIR:-/srv/trustmemory/data}"
COMPOSE_FILE="${APP_DIR}/deploy/aws/compose.yaml"

read -r -p "Type STOP TRUSTMEMORY to stop and remove containers (data preserved by default): " CONFIRM
if [[ "${CONFIRM}" != "STOP TRUSTMEMORY" ]]; then
  echo "Aborted."
  exit 1
fi

echo "Taking final backup before stopping containers..."
bash "${APP_DIR}/deploy/aws/backup.sh" || echo "WARNING: Backup could not complete; continuing with container stop."

docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" down --remove-orphans
echo "Containers stopped and removed. Caddy TLS volumes and ${DATA_DIR} remain intact."

if [[ "${PURGE_DATA}" -eq 1 ]]; then
  read -r -p "DESTRUCTIVE: Type DELETE ALL SQLITE DATA to remove ${DATA_DIR}: " CONFIRM_PURGE
  if [[ "${CONFIRM_PURGE}" != "DELETE ALL SQLITE DATA" ]]; then
    echo "Data deletion skipped."
    exit 0
  fi
  if [[ "${EUID}" -eq 0 ]]; then
    rm -rf "${DATA_DIR:?}"/*
  else
    sudo rm -rf "${DATA_DIR:?}"/*
  fi
  echo "Deleted contents of ${DATA_DIR}. Backups under /srv/trustmemory/backups were NOT deleted."
fi
