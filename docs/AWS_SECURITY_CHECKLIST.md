# TrustMemory — AWS Production Security Checklist

Verify every item before sharing the hosted URL with judges or teammates.

## Infrastructure & network

- [ ] SSH (TCP `22`) restricted in the AWS Security Group to your exact `/32` public IP (never `0.0.0.0/0`).
- [ ] Only ports `80/tcp`, `443/tcp`, and `443/udp` are open publicly.
- [ ] Backend port `8000` is **not** published on the EC2 host (`verify.sh` checks `! docker port trustmemory-backend-1 8000/tcp`).
- [ ] Caddy proxies **only** `/api/v1/*` and `/health` to `backend:8000` (docs/OpenAPI are not exposed publicly).
- [ ] HTTPS enforced via Caddy + Let's Encrypt with `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, and `2MB` request body limit.
- [ ] Root EBS volume encrypted (`Encrypted: true`, `gp3`).
- [ ] EC2 IMDSv2 enforced (`HttpTokens: required`, `HttpPutResponseHopLimit: 1`).
- [ ] UFW enabled on Ubuntu allowing only `22/tcp`, `80/tcp`, `443/tcp`, `443/udp`.
- [ ] `unattended-upgrades` enabled for security patching.

## Application & API authentication

- [ ] `APP_ENV=production`, `DEPENDENCY_MODE=live`, `ALLOW_SIMULATED_DEPENDENCIES=false`.
- [ ] `MEMORY_API_AUTH_MODE=required` and `MEMORY_API_ACCEPT_SIMULATED_REPORTS=false`.
- [ ] `MEMORY_API_KEYS` stores **SHA-256 digests** (`token_sha256`), never plaintext keys on disk.
- [ ] Separate principals configured for `admin_ops`, `agent_alpha`, `agent_beta`, and `curator_ops`.
- [ ] `verify.sh` confirms unauthenticated requests return `401` on:
  - `GET /api/v1/memory/status`
  - `GET /api/v1/transfer/decisions`
  - `POST /api/v1/agents/agent_beta/disable` *(hardened in this release branch for `dependency_mode=live`)*
- [ ] `CORS_ORIGINS` locked to the exact `https://<domain>` origin.
- [ ] `verify.sh` confirms `/health` and `/api/v1/dependencies` report `simulated_dependencies: false` / `simulated: false`.

## Container & runtime hardening

- [ ] Backend container runs as non-root user `trustmemory` (`UID/GID 10001`).
- [ ] Both containers set `security_opt: ["no-new-privileges:true"]`.
- [ ] Backend image installs runtime dependencies only (no pytest/dev extras, no optional local model weights).
- [ ] `.dockerignore` excludes `.git`, `.env*`, `*.pem`, `*.key`, `*.sqlite3*`, `data/memory/`, `data/verification/`, `data/evaluation/`, `artifacts/`.

## Secrets hygiene

- [ ] `/srv/trustmemory/env/.env.production` has `chmod 600` permissions.
- [ ] No API keys, DuckDNS tokens, `.pem` files, or `.env.production` committed to Git or shared in chat/screenshots.
- [ ] Browser stores the operator's Memory API key only in `sessionStorage` (cleared when tab closes), sent solely via `Authorization: Bearer`.
- [ ] AWS root user protected with MFA and budget alerts configured.

## Known limitations documented honestly

- Single-node EC2 deployment with embedded SQLite (`--workers 1`) is designed for hackathon demonstration and moderate concurrency, not multi-region HA.
- `DEMO_MODE=true` keeps the isolated deterministic demo endpoint available only to authenticated `admin` callers (`require_roles(principal, Role.ADMIN)`).
- Application-level rate limiting is not implemented inside FastAPI; consider Cloudflare or Caddy rate-limit modules if expecting heavy public traffic.
