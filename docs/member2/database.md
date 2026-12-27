# Member 2 — Collective Memory SQLite Foundation

Package: `backend/app/memory/` (owned by Member 2). It uses Member 1's frozen contracts
(`backend/app/contracts/`) and `PortError` types (`backend/app/ports/base.py`) read-only.

## Modules

| Module | Purpose |
| --- | --- |
| `memory/enums.py` | Member 2-only vocabulary: `MemoryTier`, `ConflictType/Status/Severity/Resolution`, `VerificationDisposition`, `AuditEntityType`, `AuditEventType` |
| `memory/db/settings.py` | `MemoryDatabaseSettings` (frozen, validated); `from_env()` |
| `memory/db/connection.py` | `MemoryDatabase` (`connect`, `connection`, `transaction`, `initialize`, `status`), pragma setup |
| `memory/db/transactions.py` | `transaction(conn, mode=...)`: `BEGIN IMMEDIATE`/`COMMIT`/`ROLLBACK`, nested `SAVEPOINT`s |
| `memory/db/schema.py` | Versioned, checksummed migrations; `apply_migrations` |
| `memory/db/fts.py` | `check_fts5` / `require_fts5` (temp-schema probe incl. `bm25()`) |
| `memory/db/errors.py` | `MemoryStorageError` family → `PortUnavailableError` / `PortConflictError` |
| `memory/db/codec.py` | Canonical UTC timestamps, deterministic JSON, SHA-256 content hashes |

## Configuration

| Variable | Default | Notes |
| --- | --- | --- |
| `MEMORY_DB_PATH` | `data/memory/trustmemory_memory.sqlite3` | Relative paths resolve against the repo root. `:memory:` and `file:` URIs are refused. |
| `MEMORY_DB_BUSY_TIMEOUT_MS` | `5000` | 0–600000 |
| `MEMORY_DB_REQUIRE_FTS5` | `true` | `initialize()` fails closed when FTS5/bm25 is missing |
| `MEMORY_DB_SYNCHRONOUS` | `NORMAL` | `NORMAL` or `FULL` |

Every connection: `isolation_level=None`, `foreign_keys=ON` (verified), `journal_mode=WAL`
(verified), `busy_timeout`, `trusted_schema=OFF`, `sqlite3.Row`. SQLite ≥ 3.38 is required
(STRICT tables + built-in JSON functions). One connection per unit of work.

## Usage

```python
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings

db = MemoryDatabase(MemoryDatabaseSettings.from_env())
status = db.initialize()          # migrate + FTS5 check, idempotent
with db.transaction() as conn:    # BEGIN IMMEDIATE ... COMMIT / ROLLBACK
    conn.execute("...")
```

Errors: busy → `MemoryDatabaseBusyError` (retryable `PortUnavailableError`); constraint
violation → `MemoryIntegrityError` (`PortConflictError`); anything else →
`MemoryStorageError`. Messages never include SQL or parameters.

## Schema (migration 1)

| Table | Contract source | Key rules |
| --- | --- | --- |
| `provenance` | `Provenance` | Deduplicated by canonical content hash |
| `episodes` | `ExperienceRecord` | PRIVATE tier only (`visibility = 'PRIVATE'`), full `record_json` |
| `lessons` | `LessonRecord` identity | `memory_tier IN (SHARED, REFERENCE)`, `authority = MEMBER_2_MEMORY_SERVICE`, deferred FK to current version |
| `lesson_versions` | `LessonRecord` + `LessonDraft` | Lifecycle per version; denormalised scope columns; `idempotency_key` UNIQUE; VERIFIED/CONDITIONAL require `verification_id` |
| `lesson_claims` | `LessonClaim` | Ordered, unique per version |
| `lesson_reference_evidence` | `ReferenceEvidence` | |
| `verification_references` | `VerificationReport` (Member 3 output, stored as reference) | `FAKE ⇔ is_simulated`; `disposition` APPLIED/REJECTED_*; `APPLIED ⇔ applied_status` |
| `outcomes` | `OutcomeFeedback` | FK to exact lesson version |
| `conflicts` | Member 2 | Pair + type unique; no self-conflict; RESOLVED/DISMISSED ⇔ resolution metadata |
| `audit_events` | Member 2 | Append-only (UPDATE/DELETE blocked by triggers); no FKs so rejections of unknown lessons are auditable |

Contract enum columns use CHECK lists generated from `backend.app.contracts.enums`, so the
schema cannot drift from the frozen contracts.

## Search index (migration 2)

`lesson_search` is an FTS5 table (`porter unicode61` tokenizer) with one row per lesson
version; its `rowid` equals the `lesson_versions` rowid. Indexed columns: `title`,
`description`, `query_pattern`, `claims` (statement + expected observation), `guidance`
(preconditions, expected effects, required conditions) and `tags` (fault type, engine,
workload, size band, action, fixture, table and columns). `avoid_when` /
`avoid_conditions` are deliberately not indexed, so "do not use when X" text never ranks
a lesson up for X.

Triggers on `lesson_versions` (insert, delete, and update of the indexed columns) keep the
index in step inside the same transaction, whatever code path writes. The migration
backfills versions stored before it. `initialize()` checks FTS5 **before** migrating, so
`MEMORY_DB_REQUIRE_FTS5=false` only skips the explicit probe: migration 2 still needs FTS5.

## Pagination indexes (migration 3)

Three indexes match the `ORDER BY` of the paginated reads, so SQLite walks the index and
stops after `LIMIT` rows instead of sorting every match:

- `idx_audit_lesson_seq` on `audit_events(lesson_id, event_seq)`: lesson audit pages.
- `idx_outcomes_lesson_created` on `outcomes(lesson_id, created_at, feedback_id)`: outcome pages.
- `idx_conflicts_detected` on `conflicts(detected_at, conflict_id)`: conflict listing.

Entity audit pages already use `idx_audit_entity(entity_type, entity_id, event_seq)`.

## Migrations

Append-only list in `schema.py`. Each migration runs in its own `BEGIN IMMEDIATE`
transaction (DDL is transactional in SQLite), is recorded in `schema_migrations` with a
checksum, and sets `PRAGMA user_version`. Startup refuses unknown (newer) migrations and
checksum mismatches. Never edit a released migration — add a new one.

## Tests

`backend/tests/memory/` — every test uses a temporary database under `tmp_path`;
`memory_seed.Seeder` stores validated objects from Member 1's contract fixtures.

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/memory
```

## Repositories (`backend/app/memory/repositories/`)

| Class / function | Responsibility |
| --- | --- |
| `EpisodeRepository` | `save_episode(ExperienceRecord)` (idempotent per `experience_id`; conflicting replay → `MemoryConflictError`), `get_episode(id, agent_id=...)`, `list_episodes(agent_id=..., task_id=None, limit=50)`, `count_episodes(agent_id=...)`. Every read is owner-scoped; another agent's episode looks exactly like a missing one. |
| `LessonRepository.publish_candidate(draft, idempotency_key, memory_tier=SHARED)` | New lesson, version 1, `CANDIDATE`. Same key + same draft → original record (`created=False`); same key + different draft/tier → `MemoryConflictError` (`CANDIDATE_PUBLICATION_FAILED`). Concurrent publishers are serialised by `BEGIN IMMEDIATE`. |
| `LessonRepository.create_version(lesson_id, draft, idempotency_key=..., expected_current_version=...)` | Appends a `CANDIDATE` version with `supersedes_version`; optimistic concurrency; must keep `fault_type`; identical content refused. Earlier versions are untouched. |
| `LessonRepository.import_lesson_record(record, verification_report=...)` | Stores an existing authoritative `LessonRecord` as given (seeding/migration). A `verification_id` must come with its bound `VerificationReport` (same lesson, version, verification and policy; all claims assessed), stored as a verification reference. No verification is evaluated. |
| `get_lesson(id, version=None)`, `get_lesson_history(id)`, `find_by_idempotency_key(key)`, `get_memory_tier(id)` | Reads return reconstructed `LessonRecord` contracts. |
| `AuditRepository`, `append_audit_event` | Audit rows are written in the same transaction as the change. |

**Reconstruction:** a `LessonDraft` is rebuilt from the normalized claims, reference evidence, provenance and scope columns. It is then compared against the canonical `draft_json` and its SHA-256 `content_hash`; any mismatch raises `MemoryCorruptionError`. Episodes are verified the same way against their indexed columns and provenance hash.

**Inputs** are re-validated against the contracts before any write, because `model_copy` can bypass validators. Invalid input raises `MemoryValidationError` (`PortValidationError`).

**Transactions:** each method opens its own unit of work, or joins a caller's connection (`conn=`) as a savepoint, so multi-step operations stay atomic. All SQL is parameterized.

## Lifecycle (`backend/app/memory/lifecycle/`)

`LifecycleService` is the **only** code that changes `lesson_versions.lifecycle_status`.

**Verification-driven** (`apply_verification_report(report)`) — the only path to `VERIFIED`/`CONDITIONAL`.
Checks run in this order, matching Member 1's `FakeMemoryAdapter`:

| Check | Error | `ErrorCode` | Stored reference |
| --- | --- | --- | --- |
| Lesson unknown | `MemoryNotFoundError` | `INVALID_REQUEST` | none (audit only) |
| Version missing or not current | `MemoryConflictError` | `VERIFICATION_SCOPE_MISMATCH` | `REJECTED_STALE` (if the version exists) |
| `policy_version` ≠ memory policy | `MemoryConflictError` | `VERIFICATION_FAILED` | `REJECTED_STALE` |
| Claims not assessed exactly once | `MemoryConflictError` | `VERIFICATION_SCOPE_MISMATCH` | `REJECTED_INVALID` |
| Simulated report while `accept_simulated_reports=False` | `MemoryConflictError` | `VERIFICATION_FAILED` | `REJECTED_INVALID` |
| Mapped status not reachable from the current status | `MemoryConflictError` | `INVALID_STATE_TRANSITION` | `REJECTED_INVALID` |

Rejection bookkeeping (the reference row plus a `VERIFICATION_REJECTED` audit event) is committed before the error is raised.

**Mapping** (identical to the fake; verified against it in the tests):
- A `VERIFIED` recommendation becomes `NEEDS_REVIEW` if any claim is contradicted. Otherwise it becomes `CONDITIONAL` if any claim has insufficient evidence. Otherwise it stays `VERIFIED`.
- A `CONDITIONAL` recommendation becomes `NEEDS_REVIEW` if any claim is contradicted, else stays `CONDITIONAL`.
- `NEEDS_REVIEW` and `QUARANTINED` recommendations pass through unchanged.

**Idempotency:**
- The same `verification_id` with an identical report returns the version as it stands now, with no new rows.
- The same ID with different content is a conflict (`VERIFICATION_FAILED`).
- Replaying a rejected report repeats the rejection.

**Manual** (`transition_status(lesson_id, version, to_status, reason=...)`):
- Allowed targets are `VERIFYING`, `NEEDS_REVIEW`, `QUARANTINED` and `DEPRECATED`, plus `CANDIDATE`, which is reachable only from `VERIFYING` (aborted verification).
- A reason is required. `expected_status` gives optimistic concurrency.
- `VERIFYING` and `CANDIDATE` apply only to the current version.

**Transition graph:**
- `QUARANTINED` can only go to `NEEDS_REVIEW` or `DEPRECATED`, so it must be released for review before re-verification.
- `DEPRECATED` is terminal.
- `VERIFIED`, `CONDITIONAL` and `NEEDS_REVIEW` accept re-verification with a new report.

**Audit:** every status change writes a `LIFECYCLE_TRANSITION` event (`from_status`, `to_status`, `driver`, actor, reason). Applied reports also write `VERIFICATION_APPLIED`. Use `lifecycle_history(lesson_id)` to read the chain.

**Policy version:** set via the `policy_version=` argument, or `policy_version_from_env()`, which reads the same `VERIFICATION_POLICY_VERSION` as Member 1 (default `verification-policy-2026.1`). Over HTTP, the policy is always the `verification_policy_version` of the `Settings` passed to `create_app` (see "Configuration sources" under the HTTP API).

**Outcomes** (`OutcomeRepository.record_outcome(feedback)`):
- Returns an `OutcomeReceipt` with `memory_mode=LIVE` and `is_simulated=False`.
- Requires the exact lesson version to exist (`MemoryNotFoundError` otherwise).
- Idempotent per `feedback_id`; different content under the same ID is a conflict.
- Audited as `OUTCOME_RECORDED`. Never changes lifecycle status.
- Read back with `get_outcome` / `list_outcomes`.

## Retrieval (`backend/app/memory/retrieval/`)

| Module | Purpose |
| --- | --- |
| `query.py` | `query_terms` / `match_expression`: free text → alphanumeric terms, each quoted and OR-ed. FTS5 syntax in the input is never passed through. |
| `index.py` | `bm25_scores`, `term_coverage`, `search_index_status`, `rebuild_search_index`, `check_search_index`, `SearchIndex` wrapper |
| `service.py` | `RetrievalService.retrieve_lessons(RetrievalQuery) -> RetrievalResponse` and `build_starter_pack(agent_id, task, *, top_k=3, include_conditional=False) -> StarterPack` |

Both methods read in one snapshot and never write (no audit events).

**Pipeline:**
1. **Lifecycle first.** For each lesson, take its newest version with an eligible status: `VERIFIED`, plus `CONDITIONAL` when `include_conditional`. Lessons with none are excluded with `lifecycle X is not eligible`.
2. **Scope.** Member 1's `check_lesson_scope(draft, task)` runs on that version. Incompatible lessons are excluded with its explanation.
3. **Rank.** BM25 with column weights title 4, description 2, query_pattern 2, claims 1.5, guidance 1, tags 1, plus the fraction of query terms matched. If the query text has no searchable terms, the task's terms are used instead.

**`RelevanceComponents`:**
- `semantic_similarity` = 0.5·coverage + 0.5·(BM25 / best BM25). It is 0 when no term matches. It is lexical, not embedding-based.
- `scope_compatibility` = 1.0, because only fully compatible lessons reach ranking.
- `lifecycle_factor` is 1.0 for VERIFIED and 0.6 for CONDITIONAL.
- `combined` = scope · lifecycle · (0.5 + 0.5·semantic). Ties are broken by raw BM25, then `lesson_id`.

Scope-compatible lessons that match no term are still returned, ranked last, with a limitation saying so.

**Results:**
- `lesson.scope_match = COMPATIBLE`, and `scope_match_explanation` is the text from `check_lesson_scope`.
- `verification_reference` is the version's `verification_id`.
- `limitations` (at most 10, each at most 240 characters) start with trust and freshness lines (see below). They can also include: no term matched; CONDITIONAL caveat; a newer version exists that is not eligible; reference tier; "lexical similarity"; simulated (FAKE) verifier; the verifier report's own limitations.

**Trust and freshness in results.** For each returned lesson, the retrieval service runs the trust model in the same read snapshot, using `TrustService`, whose policy can be injected. It puts these lines first in `limitations`, so the 10-item cap never cuts them:
1. `WARNING: LOW trust …` or `WARNING: UNTRUSTED trust …`, with the effective score and the first reason (or the first piece of missing evidence), ending "Do not apply without independent checks."
2. `WARNING: AGING evidence …` ("confirm it still holds") or `WARNING: STALE evidence …` ("re-verify before relying on this lesson"), with the age of the newest evidence and the freshness value.
3. Always: `Trust <LEVEL> (effective score x.xx, <policy>); freshness <LEVEL> (<n> days since newest <anchor> evidence).`

Trust is **informational only**:
- BM25 ranking, `RelevanceComponents`, lifecycle eligibility, scope filtering, `excluded_*` fields and starter-pack contents and IDs are identical with or without it.
- No contract field was added.
- Retrieval stays read-only.

**Response fields:**
- `total_considered` is the number of lessons.
- `excluded_count` and `excluded_reasons` cover the lifecycle and scope exclusions; reasons are formatted `"<lesson_id> v<version>: <reason>"`, at most 10.
- `memory_snapshot_version` is `sqlite-memory:schema<N>:event<max audit seq>:versions<count>`.
- `memory_mode` is `LIVE`.

**Starter packs:**
- The query text is built from the task (fault type, engine, workload, template, tables, description).
- `task_context_hash` uses Member 1's `task_context_hash(task)`.
- `pack_id` is `starter_pack_<agent_id>_<sha256(task hash | snapshot)[:16]>`, so it is stable until memory changes.
- `excluded_lessons` lists lifecycle and scope exclusions, then compatible lessons ranked below `top_k` (at most 20).
- `onboarding_notes` describe the source, the eligibility rules and an empty result.
- The defaults (`top_k=3`, VERIFIED only) match the fake adapter, and every result passes `AgentRuntime._compatible_candidates`.

## Trust and freshness (`backend/app/memory/trust/`)

| Module | Purpose |
| --- | --- |
| `model.py` | Pure, deterministic scoring: `TrustPolicy` (all tunables, versioned `trust-policy-2026.1`), `TrustInputs`, `assess_trust(inputs, now=, policy=) -> TrustAssessment` |
| `service.py` | `TrustService.assess_lesson(lesson_id, version=None)` and `assess_all()`; gathers inputs from SQLite in one read snapshot |

Assessments are **computed on demand and never stored**: nothing is written, nothing is
audited, no migration is needed, and the result always reflects current evidence and the
current clock. Lifecycle status is never changed by trust, which stays advisory; the
lifecycle service remains the only status authority.

**Inputs.** Only evidence already in memory is used:
- The lesson version's **APPLIED** verification reference. The stored Member 3 report is reused; Member 2 does not re-verify anything. Rejected or stale reports, and reports bound to a different version, are ignored.
- The draft's provenance `source_type` and `reference_evidence`.
- The memory tier.
- `OutcomeFeedback` history.

**Components** (each in 0..1):

| Component | Weight | Rule |
| --- | --- | --- |
| verification | 0.55 | Criticality-weighted claim support (CRITICAL 3, IMPORTANT 2, INFORMATIONAL 1): SUPPORTED full credit, INSUFFICIENT_EVIDENCE 0.25, CONTRADICTED or unassessed 0. ×0.5 if the report is simulated (FAKE). 0 with no applied report. |
| provenance | 0.15 | RUNBOOK_REVIEW 0.9, AGENT_RUN 0.7, STRUCTURED_LESSON 0.6, EXTERNAL_EXECUTION_TRACE 0.5, EXTERNAL_CONVERSATION 0.3; +0.1 with reference evidence; +0.1 for REFERENCE tier. |
| outcome | 0.30 | Beta(1,1) success rate. IMPROVED/SUCCESS = 1, PARTIAL = 0.5, FAILURE = 0, INCONCLUSIVE ignored. Each outcome is weighted by its own freshness decay. Outcomes of earlier versions count ×0.5; outcomes of later versions are ignored. One agent contributes at most weight 3. No outcomes → neutral 0.5. |

`trust_score = min(lifecycle cap, weighted sum)`. The lifecycle caps are VERIFIED 1.0, CONDITIONAL 0.75, CANDIDATE/VERIFYING 0.4, NEEDS_REVIEW 0.25, QUARANTINED/DEPRECATED 0.

**Freshness:**
- Age is measured from the newest evidence: the verification report's `created_at`, or a newer positive outcome (SUCCESS, IMPROVED or PARTIAL) on the same version. Without either, the version's creation time is used.
- An outcome's timestamp is capped at the time memory received it, and future dates count as age 0.
- `freshness = 0.5 ** (age_days / 90)`. FRESH is ≥ 0.7 (about 46 days or less), AGING is ≥ 0.35 (up to about 136 days), and anything older is STALE.
- FAILURE outcomes never refresh a lesson.

**Level:**
- `effective_score = trust_score × (0.6 + 0.4 × freshness)`. Staleness can cost at most 40 % of the score.
- The level comes from `effective_score`: HIGH ≥ 0.75, MEDIUM ≥ 0.5, LOW ≥ 0.25, otherwise UNTRUSTED.
- Overrides:
  - QUARANTINED, DEPRECATED, or any contradicted CRITICAL claim → UNTRUSTED.
  - No applied verification → at most LOW.
  - Simulated (FAKE) verification → at most MEDIUM.

**Output.** `TrustAssessment` contains:
- The scores, components, freshness anchor, age, outcome counts and evidence weight.
- `missing_evidence`: no verification, insufficient or unassessed claims, no fixture run, no reference evidence, no or only inconclusive outcomes.
- `reasons`: simulated verification, contradicted claims, failure-dominated outcomes, the lifecycle cap, staleness.

`TrustAssessment` is a Member 2 type, not a shared contract.

## Conflicts (`backend/app/memory/conflicts/`)

| Module | Purpose |
| --- | --- |
| `detection.py` | Pure, deterministic detectors over `LessonSnapshot`s (lesson version, its APPLIED verification report, its outcomes) |
| `repository.py` | `ConflictRepository`: store findings once, review workflow, audit, reads |
| `service.py` | `ConflictDetectionService.detect_for_lesson(lesson_id, version=None)`, the bounded and resumable `scan(start_after=None, max_lessons=None)`, and `scan_all()` → `DetectionReport` |

**Detection is lexical and rule-based.** There is no LLM and no embeddings, so every finding is explained by its stored evidence. Two lessons are compared only when their scopes overlap: same fault type, engine, workload and size band, with intersecting version ranges. Deprecated lessons are skipped.

A statement's *polarity* is read on three axes:
- `direction`: increase vs decrease.
- `valence`: improve vs degrade.
- `stability`: unchanged vs changed.

A negation word flips the whole statement. Mixed signals on one axis count as ambiguous and are ignored. "Subject" similarity is the Jaccard overlap of content words, after removing stop words and polarity words, with light stemming.

| Type | Rule | Severity |
| --- | --- | --- |
| `CONTRADICTORY_CLAIMS` | Claims of the same `claim_type` have opposite polarity on an axis (statement, else expected observation) and subject similarity ≥ 0.5 | CRITICAL if a CRITICAL↔CRITICAL pair and both lessons VERIFIED/CONDITIONAL; HIGH if any CRITICAL claim; else MEDIUM |
| `CONTRADICTORY_ACTIONS` | Same action on the same target (action, engine, table, columns, query template), but expected effects have opposite polarity on the same subject (≥ 0.5) | HIGH if both lessons eligible, else MEDIUM |
| `DUPLICATE_LESSON` | Same action and target, and ≥ 80 % content overlap (title, description, claims). Suppressed when the pair also contradicts. | MEDIUM if both eligible, else LOW |
| `VERIFICATION_DISAGREEMENT` | Same action and target; one lesson is VERIFIED/CONDITIONAL while the other's applied report CONTRADICTED claims | HIGH |
| `OUTCOME_CONTRADICTION` | A single VERIFIED/CONDITIONAL lesson with ≥ 2 FAILURE outcomes, outnumbering SUCCESS + IMPROVED on that version (`other_lesson_*` is NULL) | HIGH for VERIFIED, MEDIUM for CONDITIONAL |

`OVERLAPPING_SCOPE` exists in the enum but is not emitted: overlap alone is not a conflict.

**Evidence** (`evidence_json`) always lists the affected `lesson_id`, version and status. Depending on the type, it adds:
- the claim pairs (IDs, statements, opposing axes, similarity);
- the effect pairs;
- the action target and scope;
- verification IDs and contradicted claim IDs;
- or the outcome feedback IDs and counts.

**Versions and duplicates:**
- A conflict is bound to the exact lesson versions involved.
- The pair is stored in canonical order: the smaller `(lesson_id, version)` is the "primary". The ID is `conflict_<sha256(type|pair)[:32]>`, and the insert uses `ON CONFLICT DO NOTHING`. So A-vs-B, B-vs-A, repeated scans and concurrent runs all produce one row and one `CONFLICT_DETECTED` event.
- Re-detection never reopens or changes a closed conflict on the same versions.
- A new lesson version is checked afresh and gets new conflict rows when it still conflicts.
- Active conflicts on versions that are no longer current are kept as history. They report `is_current = False` and appear in `DetectionReport.superseded`, and `list_conflicts(current_only=True)` hides them.

**Review workflow:**
- Transitions: OPEN → UNDER_REVIEW, RESOLVED or DISMISSED. UNDER_REVIEW → OPEN, RESOLVED or DISMISSED. RESOLVED or DISMISSED → OPEN (reopen).
- `start_review`, `resolve(resolution, notes=)` (any `ConflictResolution` except FALSE_POSITIVE), `dismiss(notes=)` (stores FALSE_POSITIVE) and `reopen(reason=)` are the operations.
- `expected_status` gives optimistic concurrency.
- Invalid transitions raise `MemoryConflictError(INVALID_STATE_TRANSITION)`.
- Closing records the resolution, notes, reviewer and time. Reopening clears them, as the schema's CHECK constraints require.

**Audit:** each change is audited in the same transaction, with entity `CONFLICT`:
- `CONFLICT_DETECTED`: type, severity, affected versions.
- `CONFLICT_STATUS_CHANGED`: review and reopen.
- `CONFLICT_RESOLVED`: resolve and dismiss, with from/to status and the resolution.

`ConflictRepository.history(conflict_id)` returns the chain; `history_page(conflict_id, limit=, before_seq=)` returns it a page at a time.

**Bounded, batched scans (`ConflictScanLimits`).** A full scan compares every pair of current lessons, which is O(n²). The cost is bounded per call and the work is split into batches:

- **Windows.** `scan()` takes the current non-deprecated lessons in `lesson_id` order. Each lesson in its window is compared with every lesson whose ID sorts after it, plus its own outcome history. The call stops after `max_lessons` lessons, or earlier at a lesson boundary when the next lesson would exceed `max_pairs` comparisons. It always finishes at least one lesson. When `complete` is false, call `scan(start_after=next_cursor)` to continue. A sequence of windows checks every pair exactly once.
- **Batches.** Lessons are loaded `batch_size` at a time, so memory stays bounded. Comparison runs inside a read snapshot, which under WAL never blocks writers. Each batch's findings are then stored in their own short `BEGIN IMMEDIATE` transaction, so the write lock is never held during the comparisons.
- **Changes during a scan.** Before a finding is stored, every version that was current when it was read must still be current. Findings for versions replaced mid-scan are skipped and counted in `stale_skipped`; the next scan checks the new version. A lesson whose ID sorts before the cursor and that is added during a multi-call pass is covered by the next pass, or by `detect_for_lesson`.
- **`scan_all()`** runs windows until complete, for operators and jobs. The HTTP API exposes only the bounded `scan`.
- **`detect_for_lesson`** also loads the other lessons in batches and stores its findings after the read, with the same check.
- **Order.** Results and their order do not depend on `batch_size`.
- **Atomicity.** A scan is atomic per batch, not as a whole. Findings are idempotent, so a scan that is interrupted or repeated is safe.

`DetectionReport` fields: `created`, `existing`, `superseded`, `lessons_checked`, `pairs_compared`, `stale_skipped`, `batches`, `complete`, `next_cursor`, and `superseded_total`, which is set when `superseded` was cut to a limit.

| Variable | Default | Range | Meaning |
| --- | --- | --- | --- |
| `MEMORY_CONFLICT_SCAN_MAX_LESSONS` | 200 | 1–100000 | Lessons checked per scan call |
| `MEMORY_CONFLICT_SCAN_BATCH_SIZE` | 50 | 1–1000 | Lessons loaded per batch; one write transaction per batch |
| `MEMORY_CONFLICT_SCAN_MAX_PAIRS` | 50000 | 1–100000000 | Pair comparisons per scan call |
| `MEMORY_CONFLICT_REPORT_MAX_ITEMS` | 500 | 1–10000 | Conflicts listed per report category over HTTP; the `*_count` fields stay exact |

An invalid value makes memory requests fail closed with 503 `MEMORY_DEPENDENCY_UNAVAILABLE`.

**No automatic lifecycle changes.** Detection and resolution never touch lesson status. `QUARANTINE_BOTH`, `DEPRECATE_PRIMARY` and the other resolutions are recorded decisions. Applying one is a separate, explicit `LifecycleService.transition_status` call by the reviewer.

## HTTP API (`backend/app/memory/api/`, mounted at `/api/v1/memory`)

| Module | Purpose |
| --- | --- |
| `services.py` | `MemoryServices`: one `MemoryDatabase` plus every repository and service. It is stored on `app.state.memory_services`. If absent, it is created lazily and thread-safely on the first memory request, so starting the app never touches the database. Tests inject `MemoryServices.from_database(db)`. |
| `errors.py` | `MemoryRoute`: converts any `PortError` from a handler or dependency into the shared `ErrorResponse` envelope (see the status table below) |
| `schemas.py` | Request and response wrappers. Shared contracts are used unchanged; Member 2 read models (trust, conflicts, audit) get views. |
| `router.py` | The endpoints. Each authenticates and authorizes the caller, validates its input, calls one existing service method, and passes `X-Correlation-ID` to the audit log on writes. |
| `security.py` | API-key authentication, roles, agent binding and audit actor identity (see below) |

The router is registered in Member 1's `create_app` with one `include_router` line. That is the only change to Member 1 code. Following the existing API (and its CORS allow-list), only GET and POST are used.

| Method | Path | Service call |
| --- | --- | --- |
| GET | `/memory/status` | DB status, FTS index sync, policy versions, conflict scan limits |
| POST | `/memory/episodes` | `EpisodeRepository.save_episode` → `ExperienceReceipt` (201 new / 200 replay) |
| GET | `/memory/episodes?agent_id=&task_id=&limit=` | `list_episodes` (owner-scoped; `agent_id` required) |
| GET | `/memory/episodes/{experience_id}?agent_id=` | `get_episode` (other agents get 404) |
| POST | `/memory/lessons/candidates` | `publish_candidate` `{draft, idempotency_key, memory_tier?, actor?}` (201/200) |
| GET | `/memory/lessons?lifecycle_status=&memory_tier=&limit=&offset=` | `list_lessons` (current versions) |
| GET | `/memory/whoami` | The authenticated principal: `principal_id`, `roles`, `agent_id`, `auth_mode` and UI `permissions` (`review_conflicts`, `read_conflict_history`, `curate_lessons`, `read_audit`). Display hints only; every endpoint still enforces its own roles. |
| GET | `/memory/explorer/lessons?q=&lifecycle_status=&memory_tier=&limit=25&offset=` | `LessonExplorer.browse` (no `q`) or `.search` (FTS5/BM25). Covers current versions of **every** lifecycle status, for the Knowledge Explorer; max `limit` 100, `q` at most 500 characters |
| GET | `/memory/lessons/{id}?version=` | `get_lesson` + tier |
| GET | `/memory/lessons/{id}/versions?limit=50&offset=` | `get_lesson_history_page`: oldest first, with `total` |
| POST | `/memory/lessons/{id}/versions` | `create_version` `{draft, idempotency_key, expected_current_version, reason?}` |
| POST | `/memory/lessons/{id}/versions/{v}/transition` | `LifecycleService.transition_status` `{to_status, reason, expected_status?, actor?}` |
| POST | `/memory/verification-reports` | `apply_verification_report` (applies Member 3's report; no verification is performed) |
| GET | `/memory/lessons/{id}/lifecycle?limit=200&before_seq=` | `lifecycle_history_page` |
| POST | `/memory/outcomes` | `record_outcome` → `OutcomeReceipt` |
| GET | `/memory/lessons/{id}/outcomes?version=&limit=100&offset=` | `list_outcomes_page`. The body is still a plain list; paging is in the `X-Has-More` and `X-Next-Offset` headers. |
| POST | `/memory/retrieve` | `retrieve_lessons(RetrievalQuery)` → `RetrievalResponse` |
| POST | `/memory/starter-packs` | `build_starter_pack` `{agent_id, task, top_k=3, include_conditional=false}` → `StarterPack` |
| GET | `/memory/trust?limit=50&offset=` | `TrustService.assess_page` (ordered by `lesson_id`) |
| GET | `/memory/lessons/{id}/trust?version=` | `assess_lesson` |
| POST | `/memory/conflicts/detect` | `{lesson_id?, version?, detected_by?}`: `detect_for_lesson`. Without `lesson_id`: the bounded `scan`, with `{start_after?, max_lessons?}` (`max_lessons` can only lower the configured bound) |
| GET | `/memory/conflicts?status=&lesson_id=&conflict_type=&severity=&current_only=&limit=200&offset=` | `list_conflicts_page` (`severity`: LOW/MEDIUM/HIGH/CRITICAL) |
| GET | `/memory/conflicts/{cid}` | `get_conflict` |
| POST | `/memory/conflicts/{cid}/review` \| `resolve` \| `dismiss` \| `reopen` | Review workflow (decisions only; lifecycle is never changed) |
| GET | `/memory/conflicts/{cid}/history?limit=200&before_seq=` | Conflict audit chain |
| GET | `/memory/audit/lessons/{id}?limit=200&before_seq=` | All audit events of a lesson |
| GET | `/memory/audit/{entity_type}/{entity_id}?limit=200&before_seq=` | Audit events of any entity except `EPISODE`, which is private and refused with 422 |

### Configuration sources

- **Verification policy.** The policy comes from the `verification_policy_version` of the `Settings` passed to `create_app` (`app.state.settings`). This is the value Member 1's `/health` and `/diagnostics` report.
  - Lazily created services are built with it.
  - `POST /verification-reports` and `/status` apply it even when `app.state.memory_services` was injected with another policy (`MemoryServices.lifecycle_for`, `policy_version_for`).
  - `VERIFICATION_POLICY_VERSION` from the environment is only a fallback, for an app without `Settings`.
- **Production check.** The memory API security config uses `Settings.app_env` for its production check. `APP_ENV` is only a fallback.
- **Other sources.** The database comes from `MEMORY_DB_*`, and the conflict scan limits from `MEMORY_CONFLICT_*`.

### Pagination and resource limits

Every list endpoint takes a validated `limit` (over the maximum → 422) and paginates. Repositories read at most `limit + 1` rows, so `has_more` is exact, and they never load a full history in order to slice it.

| Endpoint | Default / max `limit` | Paging |
| --- | --- | --- |
| `/trust` | 50 / 100 | `offset` → `next_offset`. Only the page's lessons are assessed. |
| `/lessons/{id}/versions` | 50 / 200 | `offset` → `next_offset`, plus `total` |
| `/lessons/{id}/outcomes` | 100 / 500 | `offset`; `X-Has-More` and `X-Next-Offset` headers |
| `/conflicts` | 200 / 1000 | `offset` → `next_offset` |
| `/lessons` | 50 / 200 | `offset` (unchanged) |
| `/episodes` | 50 / 200 | Newest first (unchanged) |
| `/audit/...`, `/lessons/{id}/lifecycle`, `/conflicts/{cid}/history` | 200 / 1000 | Keyset: the latest `limit` events, returned oldest first. When `has_more` is true, pass `before_seq=next_before_seq` for older events. This stays stable while events are appended. |

`offset` is capped at 1,000,000. `/conflicts/detect` responses list at most `MEMORY_CONFLICT_REPORT_MAX_ITEMS` conflicts per category. `created_count`, `existing_count` and `superseded_count` are exact, and `truncated` says whether a list was cut.

**Behavior changes for callers:**
- These endpoints used to return everything and now return the first page by default: `/trust`, `/lessons/{id}/versions`, `/lessons/{id}/outcomes`, lifecycle history and conflict history.
- `/conflicts/detect` without `lesson_id` checks one bounded window per call. Check `complete` and continue with `next_cursor`.
- New response fields are additive. The body of `/lessons/{id}/outcomes` is unchanged.

**Errors.** Every error uses the shared `ErrorResponse` envelope with the correlation ID.

| Status | Cause |
| --- | --- |
| 422 `VALIDATION_ERROR` | Request validation, `MemoryValidationError` |
| 404 | `MemoryNotFoundError` (code `INVALID_REQUEST`) |
| 409 | `MemoryConflictError` / `MemoryIntegrityError`. The original code is kept, for example `INVALID_STATE_TRANSITION`, `CANDIDATE_PUBLICATION_FAILED` or `VERIFICATION_SCOPE_MISMATCH`. |
| 503 `MEMORY_DEPENDENCY_UNAVAILABLE` | Storage unavailable or busy (`retryable: true` when busy) |
| 504 | Timeout |
| 500 `INTERNAL_ERROR` | Anything unexpected. The message is opaque. |

Messages never include SQL, parameters or stack traces.

### Authentication and authorization (`security.py`)

Every `/memory` endpoint requires an authenticated **principal**. Member 1's routes are unaffected.

- **Credentials:** `Authorization: Bearer <api key>`, or `X-API-Key: <api key>`. Keys are compared by SHA-256 digest in constant time and never echoed.
- **Errors:**
  - Missing or invalid credentials: 401, `INVALID_REQUEST`, stage `AUTHENTICATION`.
  - A principal without the right role or agent: 403, `ACTION_NOT_PERMITTED`, stage `AUTHORIZATION`.
  - Invalid security configuration: 503 `MEMORY_DEPENDENCY_UNAVAILABLE` (fails closed).

| Variable | Default | Meaning |
| --- | --- | --- |
| `MEMORY_API_AUTH_MODE` | `required` | `disabled` gives every request the `local_developer` principal with all roles. It is refused when `APP_ENV=production`. |
| `MEMORY_API_KEYS` | none, so every request gets 401 | JSON list of `{"principal", "roles", "agent_id"?, "token" \| "token_sha256"}`. Plain tokens need at least 32 characters. Prefer `token_sha256` (`backend.app.memory.api.hash_token`). |
| `MEMORY_API_ACCEPT_SIMULATED_REPORTS` | `false` | When false, simulated (FAKE) verification reports submitted over HTTP are rejected (409 `VERIFICATION_FAILED`, audited). Enable only for local development with Member 1's fakes. |

Example for local development with real keys:

```powershell
$env:MEMORY_API_KEYS = '[{"principal":"verifier_m3","roles":["verifier"],"token_sha256":"<sha256 hex>"},
  {"principal":"agent_beta","roles":["agent"],"agent_id":"agent_beta","token":"<32+ random chars>"}]'
```

| Role | Grants (on top of reading shared memory) |
| --- | --- |
| *any principal* | Status, lessons, versions, lifecycle history, outcomes list, trust, conflict list and read, retrieval and starter packs |
| `agent` (needs `agent_id`) | Its **own** episodes (record, list, read), SHARED candidates whose `provenance.source_agent_id` is itself, outcomes whose `agent_id` is itself |
| `verifier` | `POST /verification-reports` (Member 3's service identity) |
| `curator` | Manual lifecycle transitions, new lesson versions, REFERENCE-tier and any-agent SHARED candidates |
| `conflict_reviewer` | Conflict detect, review, resolve, dismiss and reopen, and conflict history |
| `auditor` | `/audit/*` and conflict history |
| `admin` | Every role's rights except private episodes, which stay owner-only |

**Agent binding:**
- A principal with an `agent_id` can only retrieve, build starter packs, record outcomes and touch episodes as that agent.
- Operator principals (no `agent_id`) can retrieve and build packs for any agent, but can never read or write episodes.

**Audit identity:**
- The audit actor (and `detected_by`) is always the authenticated principal ID.
- The `actor` / `detected_by` request fields stay for compatibility. A value other than the principal is refused with 403, also when auth is disabled.

**Integration notes:**
- Member 1's CORS configuration allows only `Content-Type` and `X-Correlation-ID`. Browser clients (Knowledge Explorer) therefore cannot send `Authorization` or `X-API-Key` until `Authorization` is added to `allow_headers` in `main.py`, which is Member 1's file. Server-to-server callers are unaffected.
- Keys are static. There is no rotation or expiry, and no per-client rate limiting yet. Expensive endpoints are bounded by the pagination and scan limits above.
- Browser clients can read `X-Has-More` and `X-Next-Offset` only if Member 1's CORS configuration exposes them (`expose_headers`). The other endpoints carry paging metadata in the body.

## Knowledge Explorer (frontend)

A read-only page for browsing and searching collective memory. It is a **separate page**: `frontend/knowledge.html` with entry `src/features/memory/main.tsx`. Member 1's console (`index.html`, `App.tsx`, `vite.config.ts`, `package.json`) is unchanged. The page reuses Member 1's shared `Badge`/`StatusBadge`, `ErrorBanner`, `JsonBlock`, `Timeline`, `ApiError` and `styles.css`. `explorer.css` only adds layout.

| What | How |
| --- | --- |
| Browse and search | `GET /memory/explorer/lessons`. Lifecycle status, tier and page size filters, with offset paging (Previous/Next). Every status is shown with its badge, so candidates are never mistaken for verified lessons. |
| Lesson details | `GET /lessons/{id}?version=`: description, scope and action, expected effects, preconditions, avoid-when, claims, raw JSON |
| Version history | `GET /lessons/{id}/versions` (10 per page). Choosing a version shows that version, with a warning when it is not current. |
| Lifecycle | `GET /lessons/{id}/lifecycle` (20 newest; "Load older transitions" pages back with `before_seq`) |
| Trust and freshness | `GET /lessons/{id}/trust?version=`: levels, scores, components, missing evidence, reasons. Warnings for LOW/UNTRUSTED trust, STALE evidence and simulated verification. |
| Provenance | From the lesson draft: source type, agent, run and task, provider and model, trace, source reference, reference evidence |
| Status | `GET /memory/status` in the header: schema, search index sync, verification policy |

Each panel loads separately and has its own loading, empty and error states. Errors show the shared error envelope (code, HTTP status, correlation ID) and a Retry button; a 401 opens the API-key panel. A newer request cancels an older one (`useRemote`), so fast paging cannot show stale results. The selected lesson and version are kept in the URL hash (`#lesson=<id>&v=<n>`, validated), so a view can be bookmarked.

**Authentication.**
- The Memory API key is entered on the page and kept in `sessionStorage`, which lasts for this tab only. It is sent only as `Authorization: Bearer`, never in a URL.
- Any principal can read shared memory. Leave the key empty when the backend runs with `MEMORY_API_AUTH_MODE=disabled`.
- In development, the Vite proxy makes API calls same-origin, so Member 1's CORS settings do not matter. A deployment that serves the page from another origin still needs `Authorization` in CORS `allow_headers` (Member 1).

**Running it:**

```powershell
cd frontend
npm run dev                                   # then open http://localhost:5173/knowledge.html
npx vite build --config vite.memory.config.ts # production build of the console + both Member 2 pages (extends vite.config.ts)
node --test tests/memory/format.test.ts tests/memory/conflictFormat.test.ts  # pure helper tests (Node >= 22.6)
```

`npm run build` alone still builds only Member 1's `index.html`. To ship the explorer with it, Member 1 can either add the `knowledge.html` input to `vite.config.ts`, or use `vite.memory.config.ts`. A link or tab from the console to `/knowledge.html` is also Member 1's choice. The explorer header links back to the console.

## Conflict Review (frontend)

A page for reviewing detected conflicts: `frontend/conflicts.html` with entry `src/features/memory/conflicts/main.tsx`. It uses the same architecture as the Knowledge Explorer. Both pages share `MemoryShell.tsx` (header, Knowledge Explorer / Conflict Review tabs, footer), `ApiKeyPanel.tsx`, `api.ts`, `useRemote.ts`, `ExplorerStates.tsx` and Member 1's shared components and `styles.css`. `conflicts/conflicts.css` only adds layout.

| What | How |
| --- | --- |
| Listing | `GET /memory/conflicts` with status (default OPEN), type, severity, page size and "current lesson versions only" filters. Offset paging, with empty messages that reflect the active filters. |
| Details | `GET /memory/conflicts/{cid}`: severity and status, description, detection time and detector, a warning when a version is superseded, and the decision (resolution, reviewer, time, notes) once closed. |
| Both lesson versions | `GET /lessons/{id}?version=` for each side, at the exact conflicting version. Flagged claims are highlighted, with a link to the Knowledge Explorer. |
| Evidence | Parsed from the conflict's `evidence`: claim pairs side by side with opposing axes and subject overlap, effect pairs, content similarity, verified vs. contradicted lesson, outcome counts, the overlapping scope. Unknown keys are shown as raw values, never dropped. |
| Actions | Start review, Resolve (resolution + notes), Dismiss as false positive (notes), Reopen / Return to open (reason). Only transitions valid for the current status are offered. Resolve and dismiss send the displayed status as `expected_status`, so a concurrent change gives 409 with a "Reload conflict" button, never a silent overwrite. Notes are limited to 1–2000 characters, checked on the page and by the server. |
| Reviewer identity | `GET /memory/whoami`. The header shows the principal and whether it can review. Forms state "Recorded as <principal>". The page never sends an actor; the server records the authenticated principal. Without `conflict_reviewer` the page is read-only. |
| History | `GET /conflicts/{cid}/history` (auditor or conflict_reviewer), oldest first, with "Load older events". It refreshes after each action. |

Conflict decisions never change a lesson's lifecycle status; the page says so next to the resolution choice. The selected conflict is kept in the URL hash (`#conflict=<id>`, validated). Run it with `npm run dev` and open `http://localhost:5173/conflicts.html`. A key with `conflict_reviewer` is needed to act; an `auditor` key can read history. The build and deployment notes for the Knowledge Explorer apply here too.
