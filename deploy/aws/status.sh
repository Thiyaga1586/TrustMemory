#!/usr/bin/env bash
set -euo pipefail

# Concise operational status for TrustMemory on AWS EC2.
# Never prints environment secrets.

APP_DIR="${TRUSTMEMORY_APP_DIR:-/srv/trustmemory/app}"
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-/srv/trustmemory/env/.env.production}"
DATA_DIR="${TRUSTMEMORY_DATA_DIR:-/srv/trustmemory/data}"
BACKUP_DIR="${TRUSTMEMORY_BACKUP_DIR:-/srv/trustmemory/backups}"
LOG_DIR="${TRUSTMEMORY_LOG_DIR:-/srv/trustmemory/logs}"
COMPOSE_FILE="${APP_DIR}/deploy/aws/compose.yaml"

echo "=== TrustMemory Status ($(date -u +%Y-%m-%dT%H:%M:%SZ)) ==="
echo "Current tag:   $(cat "${LOG_DIR}/current_tag" 2>/dev/null || echo "unknown")"
echo "Last good tag: $(cat "${LOG_DIR}/last_good_tag" 2>/dev/null || echo "none")"

echo ""
echo "=== Containers ==="
docker compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" ps

echo ""
echo "=== SQLite Data Files ==="
ls -lh "${DATA_DIR}"/memory "${DATA_DIR}"/verification 2>/dev/null || echo "Data directories empty or inaccessible."

echo ""
echo "=== Latest Backups ==="
ls -lht "${BACKUP_DIR}"/trustmemory-backup-*.tar.gz 2>/dev/null | head -n 5 || echo "No backups found."

echo ""
echo "=== System Resources ==="
df -h / "${DATA_DIR}" 2>/dev/null | sed 's/^/  /'
free -h | sed 's/^/  /'
uptime | sed 's/^/  /'
