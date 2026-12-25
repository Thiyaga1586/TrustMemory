# Independent verification

`RealVerifier` implements the shared verifier and action executor interfaces.
Its sandbox creates independent baseline and candidate databases from registered,
seeded fixture definitions. The verifier assesses the exact lesson version and
persists its report and evidence in a separate SQLite database.

## Configuration

Set `VERIFICATION_EVIDENCE_PATH` to a writable SQLite path if the default
`data/verification/evidence.sqlite3` is unsuitable. The evidence database is
initialized automatically. The verifier currently implements
`verification-policy-2026.1`. An unknown policy version is rejected because
the thresholds cannot honestly be attributed to another policy.

## Supported claim semantics

The policy requires both the claim statement and its expected observation to
match a supported predicate template. The existing Member 1 extractor and
deterministic provider generate additional recognized templates.

| Claim type | Statement | Expected observation |
| --- | --- | --- |
| PERFORMANCE | The action improves the measured objective in the registered fixture. | objective improves |
| PERFORMANCE | The action worsens the measured objective in the registered fixture. | objective worsens |
| CORRECTNESS | The action preserves correct results in the registered fixture. | result correctness |
| CORRECTNESS | The action changes correct results in the registered fixture. | result incorrectness |
| SAFETY | The action stays within the registered fixture safety budget. | safety budget |

Each of the empirical predicates can request SANDBOX_RUN, TOOL_RESULT or
FIXTURE_OBSERVATION evidence. The existing generated scope claim templates
can request SCHEMA_VALIDATION and EXECUTION_TRACE.

Scope is checked against actual fixture identity, fault, engine, workload,
table-size band, version bounds, query template, target table and supported
condition polarity. The shared retrieval scope checker applies query and
structured-condition restrictions as well. Unknown textual preconditions
or claim templates lead to INSUFFICIENT_EVIDENCE. This prevents arbitrary
untrusted language from receiving a positive verdict merely because an index
experiment succeeded.

The policy independently requires the registered fault-specific remediation
objective, correctness and successful action outcomes on target and holdout
fixtures. Every submitted claim must also be supported. Material contradicted
claims or unsafe action targets are quarantined. Missing coverage, noisy
measurements or unsupported claims trigger NEEDS_REVIEW. The existing contract has no structured narrowed scope in a
verification report, so this implementation uses review for partial applicability
until a new, explicitly narrowed lesson draft can be published and verified.

Measured benefit, correctness, retry recovery and cache invalidation come from
the sandbox. The safety predicate uses correctness plus the recorded write
maintenance ratio for write-capable index/statistics experiments, with limits
of 1.10 for write-heavy workloads and 1.5 for other workloads. For other
actions it uses action success and correctness. The observed results and
thresholds describe controlled fixtures rather than production service SLOs.

## API

The routes use the existing memory API authorization configuration. Administrators
and verifiers can trigger a report, while authorized reviewers or auditors can
inspect its evidence. Publishing and lifecycle admission remain controlled by
the memory service.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | /api/v1/verification/runbooks | Obtain registered, content-hashed runbook references |
| POST | /api/v1/verification/run | Verify an existing lesson ID and optional version |
| GET | /api/v1/verification/{verification_id} | Retrieve persisted report |
| GET | /api/v1/verification/{verification_id}/evidence | Retrieve all report evidence and observations |
| GET | /api/v1/verification/evidence/{evidence_id} | Retrieve one evidence record and its measured payload |

The run endpoint executes verification and returns its report. The ordinary
three-mode orchestration flow also applies the report through Member 2's
memory port.

Example request body:

```json
{"lesson_id":"lesson_example","version":1}
```

Runbook references should be obtained from the registry endpoint and passed
unchanged into Mode 3. The service checks the ID, version, content hash and
registered metadata. It records guidance and caution text as reference
evidence and independently executes the sandbox for the candidate. Guidance
alone cannot establish empirical performance or correctness.

## Evidence retention

Report records and all their evidence records are written within one transaction
in a WAL-enabled database. Evidence IDs are bound to the lesson ID, version,
claim and fixture-run identity and can be resolved after process restart.
Incompatible modes, cross-claim references and nonfinite payloads are rejected.
A failed holdout preserves preceding target measurements without granting admission. Raw experiment evidence includes the fixture seed, checksum,
database version, action arguments, timing observations, query plans and
correctness information where applicable. Runbook evidence identifies its
reference separately.

## Focused tests

```sh
python -m pytest backend/tests/verification/test_real_verifier.py -q
```

These cover four real remediation families, target and holdout replay, unknown
claim handling, a contradicted opposing claim, runbook validation, persistent
evidence lookup, atomic reference integrity, scope rejection, unauthorized query/table/condition polarity, malformed harness binding,
holdout failure, noisy measurement abstention, claim-only bypass prevention,
concurrent evidence persistence and API role gates.
