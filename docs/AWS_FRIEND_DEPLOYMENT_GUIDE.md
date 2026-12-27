# TrustMemory — AWS Friend Deployment Guide (Single EC2 Server)

> Current low-cost proposal: read [the t3.small approval plan](AWS_SMALL_INSTANCE_PLAN.md)
> before using this older t3.medium walkthrough. The template now defaults to
> t3.small and SSH-only administration without an instance IAM role. The separate
> budget template must be approved, created and verified before compute. Nothing
> in this guide authorizes AWS resource creation or a Paid Plan upgrade.

This guide lets you deploy the complete **TrustMemory** application on your own AWS account using a single **Ubuntu 24.04 LTS `t3.medium` EC2 instance** in **Mumbai (`ap-south-1`)**, with **HTTPS (Caddy + Let's Encrypt)**, persistent SQLite storage on EBS, and **Groq API** inference.

> **Before you start:** You do **not** need RDS, NAT Gateway, a Load Balancer, Redis, Kubernetes, or a GPU. Everything runs cleanly inside two Docker Compose containers (`backend` and `web`) on one server. Estimated cost: **~$35–45/month before taxes and extra traffic** in `ap-south-1` — review [AWS Account & Credits](AWS_ACCOUNT_AND_CREDITS.md) first.

---

## Architecture on EC2

```text
Internet (HTTPS :443 / HTTP :80)
          |
   [AWS Security Group]   (80/443 public, 22 locked to YOUR IP /32 only)
          |
  [Caddy container: web]  (auto-TLS, security headers, static React UI)
     |             \
     | /api/v1/*    \ static: index.html, knowledge.html, conflicts.html
     v /health
[FastAPI container: backend]  (internal Docker network only, port 8000 NOT public)
     |                  \
     v                   v
/srv/trustmemory/data    Groq API (outbound HTTPS to api.groq.com)
(encrypted gp3 EBS)
```

---

## Step 1 — Create/access your AWS account, enable MFA & set a budget alert

1. Sign in or create your own AWS account at <https://aws.amazon.com/free/>. Do not share accounts or create duplicate accounts.
2. Enable **MFA** on your root user (IAM → Security credentials → Assign MFA device).
3. Open **Billing and Cost Management → Credits** (<https://console.aws.amazon.com/billing/home#/credits>) and confirm:
   - Your credit balance and expiry date.
   - Your plan type (Free Plan vs Paid Plan vs AWS Educate).
   - Whether `t3.medium` EC2 usage is covered by your credits (it is **not** a Free Tier-eligible instance type).
4. Create a **Budget Alert** (Billing → Budgets → Create budget):
   - Zero-spend or monthly cost budget (e.g. **$20** and **$45** alert thresholds with email notification).
5. In the top-right AWS Console region selector, choose **Asia Pacific (Mumbai) `ap-south-1`**.

---

## Step 2 — Create a Groq API key

1. Sign in at <https://console.groq.com/keys>.
2. Create an API key for TrustMemory and copy it somewhere private (password manager).
3. **Never** paste this key into chat, GitHub, screenshots, or `.env.production.example`.

---

## Step 3 — Create an EC2 Key Pair (in `ap-south-1`)

1. Open **EC2 → Key Pairs → Create key pair**.
2. Name: e.g. `trustmemory-mumbai-key`
3. Type: `ED25519` (or `RSA`), Format: `.pem`.
4. Download and save the `.pem` file safely.
5. **Lock down permissions on your `.pem` file:**
   - **Windows PowerShell:**
     ```powershell
     icacls "C:\path\to\trustmemory-mumbai-key.pem" /inheritance:r
     icacls "C:\path\to\trustmemory-mumbai-key.pem" /grant:r "$($env:USERNAME):(R)"
     ```
   - **macOS / Linux:**
     ```bash
     chmod 400 /path/to/trustmemory-mumbai-key.pem
     ```

---

## Step 4 — Deploy the CloudFormation stack

1. Find your current public IPv4 address (e.g. visit <https://checkip.amazonaws.com>) and append `/32` (example: `203.0.113.10/32`).
2. Download `deploy/aws/cloudformation.yaml` from the TrustMemory repository.
3. Open **AWS Console → CloudFormation (`ap-south-1`) → Create stack → With new resources (standard)**.
4. Choose **Upload a template file** and select `deploy/aws/cloudformation.yaml`.
5. Fill in parameters:
   - **Stack name:** `trustmemory-prod`
   - **InstanceType:** `t3.medium` (default; 2 vCPU, 4 GiB RAM)
   - **RootVolumeSizeGiB:** `30` (encrypted `gp3`)
   - **KeyPairName:** `trustmemory-mumbai-key` (from Step 3)
   - **AdminCidr:** `<your-public-ip>/32` (never `0.0.0.0/0`)
   - Leave `UbuntuAmiId` at the default SSM parameter.
6. Keep `EnableSystemsManager=false` for the proposed SSH-only profile. It creates
   no IAM role/profile. The template contains conditional IAM resources, so
   CloudFormation may still ask for capability acknowledgement; enabling them
   requires separate owner approval.
7. Click **Submit** and wait for `CREATE_COMPLETE` (~3–5 minutes).
8. Open the **Outputs** tab and save:
   - `InstanceId`
   - `PublicIp`
   - `SshCommand`

> **Note:** The root EBS volume has `DeleteOnTermination: false` and the instance has `DeletionPolicy: Retain` so deleting the stack will not silently destroy your SQLite database. See [Rollback & Recovery](AWS_ROLLBACK_AND_RECOVERY.md) and the cleanup section below before terminating resources to stop billing.

---

## Step 5 — Point a free domain (DuckDNS) to your instance

Caddy automatically obtains a trusted Let's Encrypt HTTPS certificate as soon as a public hostname points to your server's IP.

1. Go to <https://www.duckdns.org> and sign in.
2. Create a subdomain (e.g. `trustmemory-demo` → `trustmemory-demo.duckdns.org`).
3. For the chosen `trustmemory.duckdns.org`, leave its current IP alone until EC2 exists. The deployment script updates it from the EC2 host and waits for DNS before Caddy starts.
4. Copy your DuckDNS **token** privately (put it in `.env.production` on the EC2 server only). Bootstrap installs a boot and 15-minute updater even if the private config is created later.
5. (Alternative) If you own a domain, create an `A` record pointing to `PublicIp` and leave `DUCKDNS_SUBDOMAIN` / `DUCKDNS_TOKEN` blank.

---

## Step 6 — SSH into EC2, clone TrustMemory & configure `.env.production`

Connect from your laptop:

```bash
ssh -i /path/to/trustmemory-mumbai-key.pem ubuntu@<PublicIp>
```

Wait until UserData finishes initializing directories (usually < 1 min), then clone the repo:

```bash
git clone https://github.com/Thiyaga1586/TrustMemory.git /srv/trustmemory/app
cd /srv/trustmemory/app
APPROVED_SHA='paste-the-full-40-character-reviewed-PR-4-commit-SHA-here'
git fetch origin --tags --prune
git checkout --detach "$APPROVED_SHA"
test "$(git rev-parse HEAD)" = "$APPROVED_SHA"
```

The repository was confirmed public on 2026-12-27, and anonymous HTTPS Git access
worked. No deploy key, token, or GitHub login is needed for this clone. The SHA
above is filled **after PR #4 is reviewed**; never substitute the moving branch
name or unreviewed PR head. As of preparation, PR #4 is open with no submitted
review, so the approved SHA has not been selected.

Generate strong API keys and SHA-256 hashes (so plaintext keys never sit on disk):

```bash
python3 - <<'PY'
import hashlib, json, secrets

roles = [
    ("admin_ops", ["admin"], None),
    ("agent_alpha", ["agent"], "agent_alpha"),
    ("agent_beta", ["agent"], "agent_beta"),
    ("curator_ops", ["curator", "conflict_reviewer", "verifier", "auditor"], None),
]
entries = []
print("=== SAVE THESE PLAINTEXT KEYS IN YOUR PASSWORD MANAGER (NOT ON THE SERVER) ===")
for principal, role_list, agent_id in roles:
    key = secrets.token_urlsafe(32)
    print(f"{principal}: {key}")
    item = {"principal": principal, "roles": role_list, "token_sha256": hashlib.sha256(key.encode()).hexdigest()}
    if agent_id:
        item["agent_id"] = agent_id
    entries.append(item)
print("\n=== PASTE THIS SINGLE LINE INTO MEMORY_API_KEYS IN .env.production ===")
print("MEMORY_API_KEYS='" + json.dumps(entries, separators=(",", ":")) + "'")
PY
```

Copy the production env template and tighten permissions:

```bash
cp deploy/aws/.env.production.example /srv/trustmemory/env/.env.production
chmod 600 /srv/trustmemory/env/.env.production
nano /srv/trustmemory/env/.env.production
```

Fill in these values:
- `DOMAIN=trustmemory.duckdns.org`
- `ACME_EMAIL=<your-email>`
- `DUCKDNS_SUBDOMAIN=trustmemory`
- `DUCKDNS_TOKEN=<your-duckdns-token>`
- `CORS_ORIGINS=https://trustmemory.duckdns.org`
- `LLM_API_KEY=<your-groq-api-key>`
- `MEMORY_API_KEYS=<single-line JSON printed above>`

Keep `APP_ENV=production`, `DEPENDENCY_MODE=live`, `ALLOW_SIMULATED_DEPENDENCIES=false`, `MEMORY_API_AUTH_MODE=required`, and `MEMORY_API_ACCEPT_SIMULATED_REPORTS=false`.

---

## Step 7 — Run bootstrap, deploy & verify

Run host bootstrap (installs Docker Engine, Compose plugin, 2 GiB swap, UFW firewall, unattended upgrades, DuckDNS cron):

```bash
sudo bash /srv/trustmemory/app/deploy/aws/bootstrap.sh
```

Log out and SSH back in once so your `ubuntu` session picks up the `docker` group, then deploy:

```bash
cd /srv/trustmemory/app
bash deploy/aws/deploy.sh "$APPROVED_SHA"
```

Run automated post-deployment verification:

```bash
bash deploy/aws/verify.sh
```

Every line should print `PASS:`. Open your browser to:
- Agent Workspace: `https://<your-domain>/`
- Knowledge Explorer: `https://<your-domain>/knowledge.html`
- Conflict Review: `https://<your-domain>/conflicts.html`

Paste your `admin_ops` or `curator_ops` plaintext key into the API key prompt (stored only in your browser tab's `sessionStorage`).

---

## Troubleshooting (16 common failure modes)

| # | Symptom | Cause | Fix |
|---|---|---|---|
| 1 | SSH times out | Your ISP changed your public IP or wrong key | Update Security Group port 22 rule to your new `<ip>/32`. Check `chmod 400` / `icacls`. |
| 2 | `Permission denied (publickey)` | Wrong username or `.pem` file | Use `ubuntu@<PublicIp>` (not `ec2-user`). |
| 3 | `docker: permission denied` | Shell started before `usermod -aG docker` | Log out and SSH back in (or prefix with `sudo`). |
| 4 | `bootstrap.sh` fails on apt lock | Background `unattended-upgrades` running | Wait 60 seconds and re-run `sudo bash deploy/aws/bootstrap.sh`. |
| 5 | `deploy.sh` says key empty/placeholder | `.env.production` still has `replace-with-*` | Edit `/srv/trustmemory/env/.env.production` and check required keys. |
| 6 | Caddy cannot get TLS certificate | DNS not pointing to `PublicIp` or port 80 blocked | Verify `dig +short <domain>` equals `PublicIp`; check SG allows TCP 80/443. |
| 7 | DuckDNS IP stale after EC2 stop/start | Dynamic IP changed without Elastic IP | Wait for 15-min cron or run `sudo /usr/local/bin/trustmemory-duckdns-update`. |
| 8 | Backend stuck `unhealthy` on boot | Invalid `MEMORY_API_KEYS` JSON or missing Groq key | Check `docker compose -f deploy/aws/compose.yaml logs backend`. |
| 9 | `401 Unauthorized` on API/UI | Key not entered in browser or mismatch with hash | Verify plaintext key matches its `token_sha256` entry; paste into API key panel. |
| 10 | `403 Forbidden` on curator/revoke/toggle | Using an `agent` key for an admin/curator action | Use `curator_ops` or `admin_ops` key. |
| 11 | `SQLite permission denied` / readonly DB | Host `/srv/trustmemory/data` wrong ownership | Run `sudo chown -R 10001:10001 /srv/trustmemory/data`. |
| 12 | `fts5` error on startup | Custom Python image without FTS5 | Rebuild using `deploy/aws/Dockerfile.backend` (includes build-time FTS5 check). |
| 13 | Docker build OOM killed | Running on `t3.small` without swap | Ensure 2 GiB `/swapfile` from `bootstrap.sh` is active (`free -h`). |
| 14 | Groq HTTP `401` or `429` | Invalid/revoked key or free-tier rate limit | Rotate key in Groq Console, update `.env.production`, re-run `deploy.sh`. |
| 15 | Browser CORS error | `CORS_ORIGINS` missing `https://` or wrong domain | Match `CORS_ORIGINS=https://<exact-domain>` and re-run `deploy.sh`. |
| 16 | Disk almost full (`df -h`) | Old Docker images or unpruned logs | Run `docker image prune -f` (never prune volumes!). Check `/srv/trustmemory/backups`. |

---

## Safe shutdown & stopping AWS billing

To stop containers safely while keeping your SQLite database and backups:

```bash
bash /srv/trustmemory/app/deploy/aws/cleanup.sh
```

To **stop ongoing EC2 billing** after the hackathon:
1. Download any final backup from `/srv/trustmemory/backups/` via `scp`.
2. In AWS Console → **EC2 → Instances**, terminate the instance (note EBS volume stays until deleted because `DeleteOnTermination: false`).
3. Take an EBS snapshot if you want long-term archival, then delete the unattached EBS volume under **EC2 → Volumes**.
4. Delete the CloudFormation stack `trustmemory-prod`.
5. Check **Billing → Bills** the next day to confirm no active billable resources remain.
