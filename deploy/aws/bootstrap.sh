#!/usr/bin/env bash
set -euo pipefail

# Idempotent host bootstrap for TrustMemory on Ubuntu 24.04 LTS x86_64 (AWS EC2).
# Safe to re-run. Never prints secrets or touches existing SQLite data.

REPO_DIR="${TRUSTMEMORY_APP_DIR:-/srv/trustmemory/app}"
DATA_DIR="${TRUSTMEMORY_DATA_DIR:-/srv/trustmemory/data}"
ENV_DIR="${TRUSTMEMORY_ENV_DIR:-/srv/trustmemory/env}"
BACKUP_DIR="${TRUSTMEMORY_BACKUP_DIR:-/srv/trustmemory/backups}"
LOG_DIR="${TRUSTMEMORY_LOG_DIR:-/srv/trustmemory/logs}"
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-${ENV_DIR}/.env.production}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: Run bootstrap.sh with sudo (e.g. sudo bash deploy/aws/bootstrap.sh)." >&2
  exit 1
fi

echo "[1/6] Installing base packages and unattended security upgrades..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends \
  ca-certificates curl gnupg git jq ufw sqlite3 python3-minimal cron unattended-upgrades
systemctl enable --now unattended-upgrades

echo "[2/6] Configuring 2 GiB swapfile (helps Docker builds on t3.small/t3.medium)..."
if [[ ! -f /swapfile ]]; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  if ! grep -q '^/swapfile ' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
else
  chmod 600 /swapfile
  if ! swapon --show=NAME --noheadings | grep -qx '/swapfile'; then
    swapon /swapfile
  fi
  if ! grep -q '^/swapfile ' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
  echo "Existing swapfile enabled; size unchanged."
fi

echo "[3/6] Installing Docker Engine and Compose plugin from Docker's official apt repo..."
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  ARCH="$(dpkg --print-architecture)"
  CODENAME="$(. /etc/os-release && echo "${VERSION_CODENAME}")"
  echo "deb [arch=${ARCH} signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable --now docker
else
  echo "Docker already installed: $(docker --version)"
fi

if id ubuntu >/dev/null 2>&1; then
  usermod -aG docker ubuntu
fi

echo "[4/6] Creating persistent directories under /srv/trustmemory..."
install -d -m 0755 -o ubuntu -g ubuntu "${REPO_DIR}"
install -d -m 0750 -o 10001 -g 10001 "${DATA_DIR}" "${DATA_DIR}/memory" "${DATA_DIR}/verification" "${DATA_DIR}/evaluation"
install -d -m 0700 -o ubuntu -g ubuntu "${ENV_DIR}" "${BACKUP_DIR}"
install -d -m 0755 -o root -g root "${LOG_DIR}"

echo "[5/6] Configuring UFW host firewall (22, 80, 443 only; backend 8000 stays private)..."
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp comment 'SSH (also restricted to AdminCidr in AWS Security Group)'
ufw allow 80/tcp comment 'HTTP ACME and HTTPS redirect'
ufw allow 443/tcp comment 'HTTPS via Caddy'
ufw allow 443/udp comment 'HTTP/3 QUIC via Caddy'
ufw --force enable

echo "[6/6] Checking optional DuckDNS updater configuration..."
if [[ -f "${ENV_FILE}" ]]; then
  DUCKDNS_SUBDOMAIN="$(grep -E '^DUCKDNS_SUBDOMAIN=' "${ENV_FILE}" | head -n1 | cut -d= -f2- || true)"
  DUCKDNS_TOKEN="$(grep -E '^DUCKDNS_TOKEN=' "${ENV_FILE}" | head -n1 | cut -d= -f2- || true)"
  if [[ -n "${DUCKDNS_SUBDOMAIN}" && -n "${DUCKDNS_TOKEN}" ]]; then
    cat >/usr/local/bin/trustmemory-duckdns-update <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
ENV_FILE="${TRUSTMEMORY_ENV_FILE:-/srv/trustmemory/env/.env.production}"
SUB="$(grep -E '^DUCKDNS_SUBDOMAIN=' "${ENV_FILE}" | head -n1 | cut -d= -f2- || true)"
TOK="$(grep -E '^DUCKDNS_TOKEN=' "${ENV_FILE}" | head -n1 | cut -d= -f2- || true)"
if [[ -z "${SUB}" || -z "${TOK}" ]]; then
  exit 0
fi
OUT="$(curl -fsS --max-time 15 "https://www.duckdns.org/update?domains=${SUB}&token=${TOK}&ip=")"
echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) duckdns=${OUT}" >> /srv/trustmemory/logs/duckdns.log
EOF
    chmod 0700 /usr/local/bin/trustmemory-duckdns-update
    echo "*/15 * * * * root /usr/local/bin/trustmemory-duckdns-update" > /etc/cron.d/trustmemory-duckdns
    chmod 0644 /etc/cron.d/trustmemory-duckdns
    /usr/local/bin/trustmemory-duckdns-update || echo "WARNING: Initial DuckDNS update failed; check network/domain/token."
    echo "DuckDNS cron updater installed (runs every 15 min)."
  else
    echo "DuckDNS variables empty; skipping DuckDNS cron setup."
  fi
else
  echo "No ${ENV_FILE} found yet; skipping DuckDNS cron setup until env file is configured."
fi

echo "Bootstrap complete. Log out and back in if 'ubuntu' was just added to the docker group."
