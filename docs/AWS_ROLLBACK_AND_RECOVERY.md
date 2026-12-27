# TrustMemory — Rollback & Disaster Recovery

## 1. Fast application rollback (bad deploy, intact data)

Every run of `deploy/aws/deploy.sh` tags Docker images with the 12-character Git commit SHA and saves the previous tag to `/srv/trustmemory/logs/last_good_tag`.

To roll back without rebuilding or touching SQLite data:

```bash
cd /srv/trustmemory/app
bash deploy/aws/rollback.sh           # uses last_good_tag automatically
# or specify an explicit local image tag:
bash deploy/aws/rollback.sh <12-char-sha>
```

Then confirm health:

```bash
bash deploy/aws/verify.sh
```

`rollback.sh` automatically calls `backup.sh` first so you have a snapshot before switching containers.

## 2. Restoring SQLite data from backup

List available WAL-safe snapshots:

```bash
ls -lht /srv/trustmemory/backups/
```

Restore a chosen archive (verifies SHA-256 checksum, takes a safety snapshot of current data, stops backend, moves old data aside to `pre-restore-data-<timestamp>`, extracts backup, restores `10001:10001` ownership, restarts services, and waits for `/health`):

```bash
cd /srv/trustmemory/app
bash deploy/aws/restore.sh /srv/trustmemory/backups/trustmemory-backup-<STAMP>.tar.gz
```

Note: The previous data directory is preserved at `/srv/trustmemory/backups/pre-restore-data-<STAMP>` until you delete it manually.

## 3. Recovering from an EC2 instance failure

Because `cloudformation.yaml` sets `DeleteOnTermination: false` on the root EBS volume and `DeletionPolicy: Retain` on `AppInstance`:

1. Create an **EBS Snapshot** of the volume in AWS Console → **EC2 → Volumes**.
2. Launch a replacement CloudFormation stack (or instance) in `ap-south-1`.
3. Copy your latest off-host backup archive (or mount the retained EBS volume read-only) and copy `/srv/trustmemory/data/` onto the new host (`chown -R 10001:10001 /srv/trustmemory/data`).
4. Run `bootstrap.sh`, configure `/srv/trustmemory/env/.env.production` (`chmod 600`), run `deploy.sh`, and run `verify.sh`.
5. Update your DuckDNS subdomain to the new `PublicIp`.

## 4. What to back up off-host before terminating

Copy the newest `.tar.gz` and `.sha256` from EC2 to your laptop:

```bash
scp -i /path/to/trustmemory-mumbai-key.pem \
  ubuntu@<PublicIp>:/srv/trustmemory/backups/trustmemory-backup-*.tar.gz* .
```

Do **not** commit backup archives or `.env.production` to GitHub.
