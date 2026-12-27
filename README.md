# TrustMemory

**Evidence-gated collective intelligence for AI agents.**

TrustMemory lets specialist agents build up reusable knowledge from their execution traces
without trusting each other blindly. A lesson an agent contributes starts as an untrusted
**candidate**. Only Member 3's independent verification, applied by Member 2's lifecycle
service, can make it a shared, verified lesson that other agents may retrieve.

```
AGENT EXECUTION -> EXECUTION TRACE -> EXPERIENCE EXTRACTION -> STRUCTURED LESSON DRAFT
      -> COLLECTIVE MEMORY CANDIDATE -> INDEPENDENT VERIFICATION -> EVIDENCE-BACKED VERDICT
      -> COLLECTIVE MEMORY LIFECYCLE -> SCOPE-AWARE RETRIEVAL -> KNOWLEDGE TRANSFER
```

## Contents

- [Ownership](#ownership)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Features](#features)
- [Setup](#setup)
- [Running the backend](#running-the-backend)
- [Running the frontend](#running-the-frontend)
- [Authentication](#authentication)
- [Tests and checks](#tests-and-checks)
- [Evidence-Bounded Collective Intelligence](#evidence-bounded-collective-intelligence)
- [Integration status and deployment requirements](#integration-status-and-deployment-requirements)
- [Documentation](#documentation)
- [AI-tool disclosure](#ai-tool-disclosure)

## Ownership

| Area | Owner | Status |
| --- | --- | --- |
| Shared contracts and ports, agents, model provider, orchestration (modes 1–3), agent APIs, Agent Workspace UI | Member 1 | Implemented (`feat/agent-orchestration`) |
| Collective memory: SQLite storage, lifecycle, retrieval, trust and freshness, conflict detection and review, Memory API, Knowledge Explorer and Conflict Review UIs | Member 2 | Implemented and connected in live mode |
| Independent sandbox, fixture execution, verification engine, benchmark, Verification & Research UI | Member 3 | Implemented and integrated on `main` |

## Architecture

```
frontend/ (React + Vite)
  index.html       Agent Workspace (Member 1)    -> /api/v1/agents, /tasks, /modes
  knowledge.html   Knowledge Explorer (Member 2) -> /api/v1/memory/...
  conflicts.html   Conflict Review (Member 2)    -> /api/v1/memory/...

backend/app/ (FastAPI, one app: backend.app.main:app)
  contracts/       Frozen v1.0.0 Pydantic contracts shared by all members
  ports/           MemoryPort, VerifierPort, ActionExecutorPort, ProviderPort
  adapters/        Deterministic FAKE adapters for memory and verification (always labelled simulated)
  agents/, orchestration/, providers/, api/   Member 1
  memory/          Member 2: db/, repositories/, lifecycle/, retrieval/, trust/, conflicts/, api/
```

- **Ports.** Member 1's orchestration reaches memory and verification only through the
  `Protocol` ports in `backend/app/ports/` and the contracts in `backend/app/contracts/`.
  By default (`DEPENDENCY_MODE=fake`) the fake adapters are wired in.
- **Memory API.** Member 2's collective memory is a separate package (`backend/app/memory/`)
  with its own HTTP API at `/api/v1/memory`. It is mounted in the same FastAPI app by one
  `include_router` line in `backend/app/main.py`. It uses Member 1's contracts and `PortError`
  types read-only.
- **Authorities.**
  - Lifecycle status changes only through Member 2's `LifecycleService`.
  - `VERIFIED` and `CONDITIONAL` can be reached only by applying a Member 3 `VerificationReport`.
  - Trust scores and conflict decisions are advisory and never change lifecycle status.

## Tech stack

| Layer | Technology |
| --- | --- |
| Backend | Python ≥ 3.11 (tested on 3.14), FastAPI, Pydantic v2, Uvicorn |
| Memory storage | SQLite ≥ 3.38 from the Python standard library: WAL, STRICT tables, JSON functions, FTS5 full-text search with BM25 ranking. No external database, vector store or embedding model is used. |
| Frontend | React 18, TypeScript 5, Vite 5. No UI library. |
| Tests | pytest (backend); Node's built-in test runner for the Member 2 frontend helpers (Node ≥ 22.6) |

## Features

### Member 1: agents and orchestration

- Specialist agent profiles and runtime, with a bounded number of tool steps and timeouts.
- Model provider: a deterministic `fake` provider (default) or one `openai_compatible` endpoint.
- Experience extraction from traces into structured lesson drafts.
- Modes: 1 verify a lesson, 2 solve and verify, 3 runbook review.
- Agent API (`/api/v1/agents`, `/tasks`, `/modes`, `/health`, `/dependencies`) and the
  Agent Workspace UI.

See [docs/member1/README.md](docs/member1/README.md).

### Member 2: collective memory

All of it is in `backend/app/memory/`, `frontend/src/features/memory/` and their tests.
Full reference: [docs/member2/database.md](docs/member2/database.md).

- **Storage.**
  - SQLite schema with versioned, checksummed migrations.
  - Foreign keys and WAL are enforced and verified on every connection.
  - Lesson versions are immutable; content hashes are checked when records are read back.
  - The audit log is append-only.
  - Private episodes (`PRIVATE`) are stored apart from shared lessons and are visible only to
    their agent.
- **Lessons.**
  - Publishing a candidate is idempotent per idempotency key.
  - New lesson versions use optimistic concurrency.
  - Authoritative lesson records can be imported for seeding.
- **Lifecycle.**
  - `LifecycleService` is the only code that changes status.
  - Verification-driven transitions apply Member 3's report. They check the version, policy
    version and claim coverage, reject simulated reports unless allowed, and audit every
    rejection.
  - Manual transitions (curator) require a reason and follow a fixed transition graph.
  - Outcome feedback is recorded per lesson version and never changes status.
- **Retrieval.**
  - Hybrid search with FTS5 and BM25, weighted by column, plus default handcrafted domain
    vectors (`DomainEmbeddingProvider`) and optional sentence-transformer embeddings.
  - Only `VERIFIED` lessons are eligible, plus `CONDITIONAL` on request. Member 1's scope check
    is applied, and every excluded lesson comes with a reason.
  - Starter packs for agents.
- **Trust and freshness.**
  - Computed on demand from stored evidence: the applied verification report, provenance and
    outcomes.
  - Freshness decays with the age of the newest evidence.
  - Trust levels are HIGH, MEDIUM, LOW and UNTRUSTED.
  - Shown as warnings in retrieval results; in strict mode, applies a bounded trust/freshness
    multiplier to the combined rank (never changes lifecycle status).
- **Conflicts.**
  - Rule-based detectors:
    - contradictory claims;
    - contradictory actions;
    - duplicate lessons;
    - verification disagreement;
    - outcome contradiction.
  - Every finding stores its evidence and is bound to exact lesson versions. Detection is
    idempotent.
  - Review workflow: review, resolve, dismiss and reopen. Every step is audited and uses
    optimistic concurrency.
  - Full scans are bounded, batched and resumable.
- **Memory API** at `/api/v1/memory`.
  - Covers episodes, lessons and versions, lifecycle, verification reports, outcomes, retrieval,
    starter packs, trust, conflicts, audit, explorer search, status and `whoami`.
  - API-key authentication with roles and agent binding.
  - Every list is paginated with bounded limits.
  - Errors use the shared `ErrorResponse` envelope.
- **Knowledge Explorer** (`/knowledge.html`).
  - Browse and full-text search lessons of every lifecycle status.
  - Lesson detail with version history, lifecycle timeline, trust and freshness, provenance,
    and raw JSON.
- **Conflict Review** (`/conflicts.html`).
  - Conflict list filtered by status, type and severity.
  - Both lesson versions side by side, with the contradicting evidence highlighted.
  - Review, resolve (with resolution notes), dismiss and reopen actions.
  - The reviewer identity comes from the API key; a stale action is answered with 409 and a
    reload offer.
  - Audit history.

### Member 3: verification

Real SQLite fixtures and four allowlisted remediation actions, target/holdout replay, claim-level assessment, durable evidence, curated runbooks, and the 40-case comparative benchmark are available in live mode. See [Member 3 integration](docs/member3/integration.md), [verification](docs/member3/verification.md) and [evaluation](docs/member3/evaluation.md).

## Setup

Requirements: Python ≥ 3.11 whose SQLite includes FTS5 (standard CPython builds do), Node ≥ 18
(≥ 22.6 for the frontend unit tests), and npm.

Windows PowerShell, from the repository root:

```powershell
py -3.13 -m venv .venv                 # any Python >= 3.11
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

cd frontend
npm install
cd ..

Copy-Item .env.example .env            # optional; see "Configuration" below
```

`scripts\member1\setup.ps1` does the same Python and npm steps.

### Configuration

- **Member 1 settings** are documented in [.env.example](.env.example): `APP_ENV`,
  `LLM_PROVIDER`, `DEPENDENCY_MODE`, `VERIFICATION_POLICY_VERSION`, `CORS_ORIGINS` and others.
- **Member 2 settings** are read from the environment and all have safe defaults:

| Variable | Default | Purpose |
| --- | --- | --- |
| `MEMORY_DB_PATH` | `data/memory/trustmemory_memory.sqlite3` | Memory database. Relative paths resolve against the repo root; the folder is created on first use and is git-ignored. |
| `MEMORY_DB_BUSY_TIMEOUT_MS`, `MEMORY_DB_REQUIRE_FTS5`, `MEMORY_DB_SYNCHRONOUS` | `5000`, `true`, `NORMAL` | SQLite tuning |
| `MEMORY_API_AUTH_MODE` | `required` | `required` or `disabled` (see [Authentication](#authentication)) |
| `MEMORY_API_KEYS` | none | API keys and roles, as JSON |
| `MEMORY_API_ACCEPT_SIMULATED_REPORTS` | `false` | Accept FAKE verification reports over HTTP (local development only) |
| `MEMORY_CONFLICT_SCAN_MAX_LESSONS`, `_BATCH_SIZE`, `_MAX_PAIRS`, `MEMORY_CONFLICT_REPORT_MAX_ITEMS` | `200`, `50`, `50000`, `500` | Limits for conflict scans |

The database is created and migrated on the first memory request, not when the app starts.
The verification policy version the memory service uses is Member 1's
`VERIFICATION_POLICY_VERSION`, taken from the settings passed to `create_app`.

## Running the backend

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --port 8000
# or: .\scripts\member1\run_backend.ps1
```

- API docs: <http://localhost:8000/docs>
- Health: <http://localhost:8000/health>
- Memory status: `GET http://localhost:8000/api/v1/memory/status` (needs an API key, see below).

For local development without keys, disable Memory API authentication (refused when
`APP_ENV=production`):

```powershell
$env:MEMORY_API_AUTH_MODE = "disabled"
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --reload --port 8000
```

## Running the frontend

```powershell
cd frontend
npm run dev                  # or: ..\scripts\member1\run_frontend.ps1
```

| Page | URL | Owner |
| --- | --- | --- |
| Agent Workspace | <http://localhost:5173/> | Member 1 |
| Knowledge Explorer | <http://localhost:5173/knowledge.html> | Member 2 |
| Conflict Review | <http://localhost:5173/conflicts.html> | Member 2 |

The Vite dev server proxies `/api` and `/health` to `http://localhost:8000`; set
`VITE_API_TARGET` to use another backend. Because of the proxy the pages call the API
same-origin, so CORS does not apply in development.

On the Member 2 pages, enter a Memory API key in the key panel. Leave it empty when the backend
runs with `MEMORY_API_AUTH_MODE=disabled`. The key is kept in `sessionStorage` for this browser
tab only and is sent only as an `Authorization: Bearer` header.

**Production builds:**

```powershell
cd frontend
npm run build                                   # builds index.html + knowledge.html + conflicts.html via vite.config.ts
```

`frontend/vite.config.ts` directly configures all three entry points (`index.html`,
`knowledge.html`, `conflicts.html`).

## Authentication

Member 1's endpoints (`/api/v1/agents`, `/tasks`, `/modes`, `/health`) have no authentication.

Every Member 2 endpoint under `/api/v1/memory` requires an authenticated principal:

- **Credentials.** Send `Authorization: Bearer <key>` or `X-API-Key: <key>`. Keys are compared
  by SHA-256 digest in constant time and are never echoed back.
- **Keys.** `MEMORY_API_KEYS` is a JSON list of
  `{"principal", "roles", "agent_id"?, "token" | "token_sha256"}`.
  - Plain tokens need at least 32 characters.
  - Prefer `token_sha256`; compute it with `backend.app.memory.api.hash_token`.
  - With no keys configured, every request gets 401.
- **Identity.** The audit actor is always the authenticated principal. An `actor` or
  `detected_by` value in a request body that differs from it is refused with 403.
- **Errors.** Missing or wrong credentials give 401. A missing role or a different agent gives
  403. An invalid security configuration fails closed with 503.

| Role | Can additionally |
| --- | --- |
| any principal | Read shared memory: status, lessons, versions, lifecycle, outcomes, trust, conflicts, retrieval, starter packs, explorer |
| `agent` (with `agent_id`) | Record and read its own private episodes, publish its own SHARED candidates, record its own outcomes |
| `verifier` | Apply verification reports (Member 3's service identity) |
| `curator` | Manual lifecycle transitions, new lesson versions, REFERENCE-tier candidates |
| `conflict_reviewer` | Detect, review, resolve, dismiss and reopen conflicts, and read conflict history |
| `auditor` | Read the audit log and conflict history |
| `admin` | All of the above except private episodes, which stay owner-only |

Example for local development (PowerShell):

```powershell
$env:MEMORY_API_KEYS = '[{"principal":"reviewer_1","roles":["conflict_reviewer","auditor"],"token":"<32+ random characters>"},
  {"principal":"agent_beta","roles":["agent"],"agent_id":"agent_beta","token":"<32+ random characters>"}]'
```

`GET /api/v1/memory/whoami` returns the principal, its roles and which UI actions it may take.

## Tests and checks

```powershell
# Whole backend suite (807 tests passed on ab10234 / Windows 11)
.\.venv\Scripts\python.exe -m pytest backend/tests --tb=short

# Member 2 memory tests (488 tests; each test uses its own temporary SQLite database)
.\.venv\Scripts\python.exe -m pytest backend/tests/memory

# Transfer & Mode 2 gate tests (includes P0/P1 PS12 hardening integration tests)
.\.venv\Scripts\python.exe -m pytest backend/tests/transfer -ra

# Frontend type-check and production build (all 3 HTML entry points)
cd frontend
npx tsc -b
npm run build

# Frontend unit tests (21 tests; Node >= 22.6)
node --test tests/experience/*.test.ts tests/memory/*.test.ts
```

`scripts\member1\run_tests.ps1` and `scripts\member1\smoke_test.ps1` run Member 1's checks.

## Evidence-Bounded Collective Intelligence

TrustMemory's central principle is: **a lesson being `VERIFIED` does not mean it is universally
applicable — it means its claims are supported within a specific evidence boundary.**

On branch `feat/mode2-evidence-bounded-orchestration`, TrustMemory integrates an additive,
zero-migration transfer-safety layer (`backend/app/transfer/`, mounted at `/api/v1/transfer/*`,
and **wired directly into `ModeService.run_mode_2`**) without modifying Member 2's checksummed
SQLite migrations, disabling strict retrieval, or weakening Member 3's verifier thresholds:

1. **Verified Applicability Contracts** — explicit machine-readable validity envelopes
   (`engine`, `engine_version`, `fixture_id`, `workload_type`, `table_ids`, `query_template_id`,
   separated correctness vs. performance claims, explicit contraindications). Missing fields are
   represented as `unknown` and never act as wildcards.
2. **Two-Stage Gate-Aware Mode 2 Delivery** — Stage A (`discover_gate_candidates`) performs
   bounded discovery of cross-agent `VERIFIED` lessons (excluding revoked, `pending_memory_sync`,
   missing-verification, and same-agent lessons). Stage B (`authorize_starter_pack`) evaluates
   every candidate through `CounterfactualTransferGate` (`DIRECT_TRANSFER` | `PROBE_REQUIRED` |
   `ABSTAIN`). Rejected content **never** enters `AgentRuntime` or any LLM prompt; gate errors
   fail closed.
3. **Isolated Counterfactual Probing** — near-boundary transfers execute on a disposable SQLite
   copy bound to `(lesson_id, lesson_version, task_fingerprint, workload, engine_version)` and
   enforced against write-overhead budgets (`1.10x` write-heavy / `1.50x` read-heavy). Single
   probes never widen the global contract.
4. **Lineage-Complete Recovery** — WAL-enabled SQLite sidecar
   (`<memory_db_path>.transfer.sqlite3`) tracking `DERIVED_FROM`, `DELIVERED_TO`, and
   `DECIDED_WITH` edges with cycle-safe BFS cascading revocation, `pending_memory_sync`
   fail-closed reconciliation, and `state_closure`, `holder_closure`, and `decision_closure`
   ratios. Unused delivered lessons are recorded explicitly as `lesson_unused` rather than
   receiving fabricated `DECIDED_WITH` receipts.
5. **Independence-Aware Evidence (evaluation helper)** — `assess_evidence_independence()`
   is implemented and evaluated in an adversarial echo-amplification mechanism scenario
   (`transfer_safety`); it is not yet enforced inside the live verification admission path.

API endpoints under `/api/v1/transfer` (all 6 routes):
`POST /evaluate`, `GET /contracts/{lesson_id}`, `GET /lineage/{lesson_id}`,
`GET /probes/{probe_id}`, `POST /revoke`, `GET /decisions`.

**Tracked public live Groq replay pair (clean-clone reproducible):**
`demo_evidence/live-groq-20261226T112934Z/raw_redacted.json` and `summary.json`
(recorded live Groq run `20261226T112934Z` from backend SHA `73a1c9811a24e89a32a5d485f08876eded6a37e2`;
0 secret/PII hits). Import both files together via
**Workspace → Inspect knowledge transfer → Recorded replay → Experiment artifacts**.
The bundled `frontend/public/research/recorded-transfer.json` is a separate deterministic
simulated example.

```powershell
# Self-contained 4-part judge demo (real SQLite memory, verifier, sandbox & lineage recovery)
.\.venv\Scripts\python.exe scripts/evidence_bounded_demo.py

# Mechanism suite (8 scenarios + 3 ablations, retrievability-based zombie check)
.\.venv\Scripts\python.exe -m backend.app.evaluation.transfer_safety --output data/evaluation/transfer-safety-v1

# Frozen PS12 4-policy population benchmark (576 executions, SHA-256 verified)
.\.venv\Scripts\python.exe scripts/ps12_four_policy_benchmark.py --output data/evaluation/ps12-four-policy-repro

# Focused deterministic transfer & Mode 2 gate tests
.\.venv\Scripts\python.exe -m pytest backend/tests/transfer -ra

# Fresh zero-episode live Groq Mode 2 test (enter key ONLY in local secure prompt)
$env:MEMORY_DB_PATH = "data/memory/final_cold_mode2_18021.sqlite3"
.\.venv\Scripts\python.exe scripts/launch_groq.py --port 18021
# In a second terminal:
.\.venv\Scripts\python.exe scripts/run_final_cold_groq_mode2.py
```

**Demo video:** *Placeholder — add public/unlisted 2–3 minute video URL before final submission.*
See the timestamped script and recording checklist in [docs/demo/final_judge_demo.md](docs/demo/final_judge_demo.md).

**Summary of reported benchmarks (kept strictly separate):**
- **8-scenario mechanism suite (`transfer_safety`):** `trustmemory_evidence_bounded` `8/8 (1.000)`,
  `0` harmful, `0` zombies vs. `6/8` current (`1` zombie) and `2/8` unchecked (`3` harmful, `2`
  zombies); removing contracts drops to `5/8`, removing probes to `7/8`, removing lineage
  recovery to `7/8`.
- **576-task frozen PS12 population benchmark (`ps12_v1.json`, `SHA-256: 2b420e7a7c531a53458fd998db3f88f755ec17bd698332420ac24afecb59d05f`):**
  Studies are kept strictly separate by environment:
  - *UI author's local macOS run (`frontend/public/research/population.json`):* all four policies
    scored **`119/144`** task success (no task-success uplift claimed), while TrustMemory cut
    median diagnostic steps (`26` → `16`), median duplicate steps (`11` → `0`), and harmful
    retrievals (`82/132` unchecked → `0/95`).
  - *Windows 11 run:* `92/144` no-sharing, `95/144` unchecked, `94/144` current, `97/144`
    evidence-bounded (`0/12` false accepts; paired differences not statistically significant).
  - *Metric note:* negative transfer counts a harmful first shared attempt even if a fallback
    diagnostic action later succeeds within the tool budget. Strict retrieval pre-filtered
    incompatible candidates in this workload, so the gate saw `0` probes and `0` abstentions here.

**Frontend & UI integration:** The full integrated frontend (`feat/ui`, merged into
`integration/final-release`) includes the Knowledge-transfer Workspace (`/?page=transfer`),
version-specific applicability contracts, probe evidence viewer (`/api/v1/transfer/probes/{probe_id}`),
curator revocation/recovery controls, recorded replay import (`raw_redacted.json` +
`summary.json`), Evaluation Center research studies, model-response history, page-specific Help,
and optional local Ollama `qwen3.5:9b` support. See
[UI/backend handoff review](docs/integration/UI_BACKEND_HANDOFF_REVIEW.md),
[Groq live validation](docs/member3/GROQ_LIVE_VALIDATION.md), and
[Ollama UI checkpoint](docs/member3/OLLAMA_UI_CHECKPOINT.md).

See [final contribution summary](docs/research/final_contribution_summary.md),
[novelty positioning](docs/research/novelty_positioning.md),
[architecture](docs/architecture/evidence_bounded_transfer.md),
[population benchmark comparison](docs/evaluation/population_benchmark_comparison.md),
[transfer-safety results](docs/evaluation/transfer_safety_results.md),
[live Mode 2 evidence](docs/evaluation/live_mode2_transfer_evidence.md), and
[final judge demo script](docs/demo/final_judge_demo.md).

## Integration status and deployment requirements

`DEPENDENCY_MODE=live` connects Member 1 to persistent collective memory and the real SQLite verifier. The application shares one memory service instance with the memory HTTP API. All three modes are covered by integration tests using the four actions. The deterministic provider may be used for local testing, with its simulated label preserved.

```sh
DEPENDENCY_MODE=live LLM_PROVIDER=fake MEMORY_API_AUTH_MODE=disabled python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
python -m backend.app.evaluation --output data/evaluation
```

The live application integrates SQLite fixtures and verification alongside the Knowledge-transfer
Workspace, Evaluation Center research studies, Knowledge Explorer applicability details, and
Curator recovery controls. The live orchestration APIs require existing memory credentials
unless local development authentication is explicitly disabled.

**Deployment requirements:**

- **Build all pages.** `npm run build` uses `frontend/vite.config.ts` to build `index.html`,
  `knowledge.html`, and `conflicts.html`.
- **CORS.** Needed only if the frontend is served from a different origin than the API.
  Member 1's CORS settings in `backend/app/main.py` must then add `Authorization` to
  `allow_headers` and `X-Has-More` and `X-Next-Offset` to `expose_headers`. Same-origin hosting
  (a reverse proxy, as in development) needs no change.
- **Authentication in production.** Keep `MEMORY_API_AUTH_MODE=required` (`disabled` is refused
  when `APP_ENV=production`). Configure `MEMORY_API_KEYS` with `token_sha256` entries from a
  secret store, and serve over HTTPS.
  - Keys are static: there is no rotation, expiry or per-client rate limiting yet.
  - Expensive endpoints are bounded by pagination and conflict scan limits.
- **Database.**
  - Put `MEMORY_DB_PATH` on persistent local disk. SQLite WAL is not safe on network file
    systems.
  - Run a single backend instance, or several on the same host, against the file.
  - Back up the `.sqlite3` file together with its `-wal` file.
  - Migrations run automatically on first use and refuse an unknown or modified schema.
- **Simulated data.** Keep `ALLOW_SIMULATED_DEPENDENCIES=false` in production. Member 1 then
  refuses the fake adapters when `APP_ENV=production`, FAKE verification reports always fail
  closed there, and the Memory API rejects simulated reports by default.

## Documentation

- Member 2: [Collective memory reference](docs/member2/database.md). It covers the schema,
  lifecycle, retrieval, trust, conflicts, the HTTP API, authentication, limits and both UIs.
- Member 1:
  - [Docs index](docs/member1/README.md)
  - [Architecture](docs/member1/architecture.md)
  - [Agents](docs/member1/agents.md)
  - [Orchestration and modes](docs/member1/orchestration.md)
  - [State machine](docs/member1/state_machine.md)
  - [Extraction](docs/member1/extraction.md)
  - [API reference](docs/member1/API.md)
  - [Provider setup](docs/member1/provider_setup.md)
  - [Integration dependencies](docs/member1/integration_dependencies.md)
  - [Testing](docs/member1/testing.md)
  - [Handoff](docs/member1/handoff.md)
  - [Repository audit](docs/member1/repository_audit.md)

### Launch with a private Groq key

From the repository root, use your project Python environment:

```bash
python scripts/launch_groq.py
```

The terminal prompts for your Groq API key with hidden input. It passes the key
to the backend process and does not write it to a file. If `LLM_API_KEY` is
already set in the environment, the launcher uses it. Restarting without that
variable prompts again. Use `--port 8011` if port 8000 is occupied and point
Vite's `VITE_API_TARGET` at the same port. The launcher selects Groq GPT-OSS
120B and live memory and verification. Agent calls send task data to Groq.
Automatic model failover is not enabled by this launcher.

The launcher automatically uses `.venv` when present. If it is missing, set it up
with Python 3.11 or newer, for example on macOS with Homebrew Python 3.13:

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -e .
python3 scripts/launch_groq.py
```

The key is requested after the Python dependency check.

The local Groq launcher binds to 127.0.0.1 and defaults memory API authentication
to disabled for local development. Set `MEMORY_API_AUTH_MODE=required` and
configure `MEMORY_API_KEYS` to require authentication. Never expose the
unauthenticated development server to a network.

The Groq launcher now enables live failover in order from GPT-OSS 120B to
GPT-OSS 20B to local Ollama `qwen3.5:9b`. Failover occurs on timeouts,
rate limits and service outages. Authentication and invalid requests stop the
run for correction. The selected provider and model appear in execution
traces. No simulated provider is used as a fallback.

For the optional local fallback on macOS, install Ollama, start it, and run

```bash
ollama pull qwen3.5:9b
ollama list
```

The launcher checks the local model before using it. Without Ollama or the
model, a cloud outage returns an error. Override `OLLAMA_MODEL` for a
smaller installed model if needed. Run the launcher again after changing
configuration. Local inference and cloud access require separate smoke tests.

## AI-tool disclosure

In accordance with LearningPanda National AI Agents Hackathon 2026 rules, this repository was
developed with assistance from AI coding tools, including **Google Antigravity** and **ChatGPT**
(architecture review, code auditing, implementation, debugging, testing, and documentation)
alongside team-authored design, verification, and benchmark decisions. All test results,
benchmark metrics, and live transfer logs reported in this repository were executed locally
against real code and databases; simulated (`fake`) adapters and deterministic benchmarks are
explicitly labelled and separated from live LLM runs.

### Latest transfer and UI integration

Workspace links to the knowledge-transfer view at `/?page=transfer`. Experiment
results have a Transfer tab, and Knowledge Explorer exposes version-specific
applicability evidence and curator recovery controls. Evaluation Center presents
recorded four-policy population and eight-scenario transfer-safety studies
separately. Recorded replay supports genuine cold-runner artifact imports and
includes an explicitly labelled deterministic SQLite example.

The [latest integration review](docs/integration/UI_BACKEND_HANDOFF_REVIEW.md)
records the merged backend revision, safety audit, actual local measurements,
validation results and remaining replay/release dependencies.

## AWS deployment package

A self-contained single-node **AWS EC2 (Mumbai `ap-south-1`)** deployment package is included
under `deploy/aws/` (CloudFormation, Dockerfiles, Compose, Caddy auto-HTTPS, and operational
scripts for Ubuntu 24.04 LTS + Groq API):

- [Friend Deployment Guide (step-by-step)](docs/AWS_FRIEND_DEPLOYMENT_GUIDE.md)
- [AWS Account, Credits & Cost Planning](docs/AWS_ACCOUNT_AND_CREDITS.md)
- [Operations Runbook](docs/AWS_OPERATIONS.md)
- [Production Security Checklist](docs/AWS_SECURITY_CHECKLIST.md)
- [Rollback & Disaster Recovery](docs/AWS_ROLLBACK_AND_RECOVERY.md)
