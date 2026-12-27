#!/usr/bin/env bash
set -euo pipefail

# WAL-safe online SQLite backup for TrustMemory persistent storage.
# Uses Python's sqlite3.Connection.backup() API so backups stay consistent even
# while the live backend is running in WAL mode.

DATA_DIR="${TRUSTMEMORY_DATA_DIR:-/srv/trustmemory/data}"
BACKUP_DIR="${TRUSTMEMORY_BACKUP_DIR:-/srv/trustmemory/backups}"
KEEP_BACKUPS="${TRUSTMEMORY_KEEP_BACKUPS:-7}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
STAGE="$(mktemp -d "${BACKUP_DIR}/.stage-${STAMP}-XXXXXX")"
ARCHIVE="${BACKUP_DIR}/trustmemory-backup-${STAMP}.tar.gz"

cleanup() {
  rm -rf "${STAGE}"
}
trap cleanup EXIT

mkdir -p "${BACKUP_DIR}"
echo "[1/3] Creating WAL-safe online snapshots from ${DATA_DIR}..."

python3 - "${DATA_DIR}" "${STAGE}" <<'PY'
import pathlib
import shutil
import sqlite3
import sys

src_root = pathlib.Path(sys.argv[1])
dst_root = pathlib.Path(sys.argv[2])

if not src_root.exists():
    print(f"ERROR: Data directory does not exist: {src_root}", file=sys.stderr)
    sys.exit(1)

backed_up = 0
for path in sorted(src_root.rglob("*")):
    if not path.is_file():
        continue
    # Skip transient WAL/SHM files; Connection.backup captures committed WAL state.
    if path.name.endswith(("-wal", "-shm", "-journal")):
        continue
    rel = path.relative_to(src_root)
    target = dst_root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if path.name.endswith((".sqlite3", ".db")):
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30) as src, \
             sqlite3.connect(target) as dst:
            src.backup(dst)
        # Quick integrity check on the snapshot itself.
        with sqlite3.connect(target) as check_conn:
            result = check_conn.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                print(f"ERROR: Snapshot integrity check failed for {rel}: {result}", file=sys.stderr)
                sys.exit(1)
        backed_up += 1
        print(f"  snapshot (sqlite): {rel}")
    else:
        shutil.copy2(path, target)
        print(f"  copied (file):     {rel}")

print(f"Total SQLite databases snapshotted: {backed_up}")
PY

echo "[2/3] Compressing archive and generating SHA-256 checksum..."
tar -C "${STAGE}" -czf "${ARCHIVE}" .
sha256sum "${ARCHIVE}" > "${ARCHIVE}.sha256"
chmod 600 "${ARCHIVE}" "${ARCHIVE}.sha256"

echo "[3/3] Pruning old backups (keeping newest ${KEEP_BACKUPS})..."
mapfile -t OLD_BACKUPS < <(ls -1t "${BACKUP_DIR}"/trustmemory-backup-*.tar.gz 2>/dev/null | tail -n +"$((KEEP_BACKUPS + 1))" || true)
for f in "${OLD_BACKUPS[@]}"; do
  rm -f "${f}" "${f}.sha256"
  echo "  removed old backup: $(basename "${f}")"
done

echo "Backup complete: ${ARCHIVE}"
echo "Checksum file:   ${ARCHIVE}.sha256"
