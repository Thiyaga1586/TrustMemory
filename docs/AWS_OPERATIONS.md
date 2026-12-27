# TrustMemory — AWS Operations Runbook

All operational commands assume SSH access to `/srv/trustmemory/app` as `ubuntu`.

## Routine commands

| Task | Command |
| --- | --- |
| Status snapshot (containers, DBs, backups, RAM/disk) | `bash deploy/aws/status.sh` |
| Live verification checks (HTTPS, auth, routes, TLS) | `bash deploy/aws/verify.sh` |
| Deploy the reviewed PR #4 commit | `bash deploy/aws/deploy.sh <full-40-character-reviewed-SHA>` |
| WAL-safe SQLite backup | `bash deploy/aws/backup.sh` |
| Restore from backup archive | `bash deploy/aws/restore.sh /srv/trustmemory/backups/<file>.tar.gz` |
| Roll back to previous image tag | `bash deploy/aws/rollback.sh [tag]` |
| Stop containers safely (preserves data) | `bash deploy/aws/cleanup.sh` |

## Viewing logs safely

```bash
cd /srv/trustmemory/app
docker compose -f deploy/aws/compose.yaml logs -f --tail=100 backend
docker compose -f deploy/aws/compose.yaml logs -f --tail=100 web
tail -n 50 /srv/trustmemory/logs/duckdns.log
```

Log rotation is enforced in `deploy/aws/compose.yaml` (`json-file`: backend `10m × 5`, web `10m × 3`).

## Automated daily SQLite backup (recommended)

Install a cron job for daily 02:30 UTC backups (keeps newest 7 archives by default):

```bash
echo '30 2 * * * ubuntu bash /srv/trustmemory/app/deploy/aws/backup.sh >> /srv/trustmemory/logs/backup.log 2>&1' | sudo tee /etc/cron.d/trustmemory-backup
sudo chmod 0644 /etc/cron.d/trustmemory-backup
```

`backup.sh` uses Python's `sqlite3.Connection.backup()` API and runs `PRAGMA integrity_check` on every snapshotted database (`trustmemory_memory.sqlite3`, `trustmemory_memory.sqlite3.transfer.sqlite3`, `evidence.sqlite3`).

## Persistent paths on EC2

| Host path | Container path | Purpose |
| --- | --- | --- |
| `/srv/trustmemory/data/memory/` | `/data/memory/` | Member 2 SQLite DB + `.transfer.sqlite3` lineage sidecar |
| `/srv/trustmemory/data/verification/` | `/data/verification/` | Member 3 durable verification evidence DB |
| `/srv/trustmemory/data/evaluation/` | `/data/evaluation/` | Benchmark run outputs & archived evidence |
| `/srv/trustmemory/env/.env.production` | injected via `env_file` | Production secrets (`chmod 600`, never committed) |
| `/srv/trustmemory/backups/` | host only | Timestamped `.tar.gz` + `.sha256` SQLite snapshots |
| Docker volumes `caddy_data`, `caddy_config` | `/data`, `/config` in `web` | Let's Encrypt TLS certificates & Caddy state |

> **Critical:** Never run `docker compose down -v`. That deletes Caddy's TLS volumes. `cleanup.sh` safely omits `-v`.

## Rotating Groq or API keys

1. Generate the replacement key in Groq Console (or via Python `secrets.token_urlsafe(32)` + SHA-256 for `MEMORY_API_KEYS`).
2. Edit `/srv/trustmemory/env/.env.production` (`chmod 600`).
3. Run `bash /srv/trustmemory/app/deploy/aws/deploy.sh <full-40-character-reviewed-SHA>` to recreate the backend container with the new env.
4. Run `bash /srv/trustmemory/app/deploy/aws/verify.sh`.
5. Revoke the old key in Groq Console once verified.

## Single-replica constraint

Keep `--workers 1` in `Dockerfile.backend` and a single `backend` container in `compose.yaml`. TrustMemory uses embedded SQLite with WAL and an in-memory `RunManager` for `/api/v1/tasks/{run_id}`; running multiple backend replicas against the same SQLite files risks lock contention and inconsistent task lookups.
