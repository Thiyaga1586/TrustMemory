# Latest backend and UI handoff review

The latest canonical backend revision `73a1c98` is merged into `feat/ui` through
merge commit `289379f`. A final remote fetch confirmed that the canonical backend
is an ancestor of this branch. Existing frontend work, Groq routing and Ollama
support are preserved.

## What was integrated

The new backend connects evidence-bounded candidate discovery and authorization
to actual Mode 2 orchestration. Authorized lessons have delivery receipts.
Applied lessons have decision receipts. Unused deliveries remain distinguishable
from actual application. Provider-specific service construction now explicitly
retains the shared lineage store, including local Ollama and Groq-only execution.

The existing six application areas remain available. Added surfaces include:

- Workspace’s knowledge-transfer view at `/?page=transfer`, with live audit
  records, task/agent/decision search and incremental disclosure.
- A Transfer tab in experiment results, bound to the receiving task ID.
- Version-specific applicability details in Knowledge Explorer, with a link to
  transfer history. Conditions and technical evidence are collapsed by default.
- Matched, mismatched and unknown conditions, actual initial/final gate decisions,
  backend rationale, evidence references, probe outcomes and delivery history.
- A read-only probe endpoint and display of actual baseline/candidate timings,
  correctness, performance conclusiveness, write overhead and the saved budget.
  The endpoint excludes the reusable experiment payload. Older probes without a
  recorded budget display that measurement as unavailable.
- Curator recovery controls with required reason, exact lesson version, server
  authorization, explicit failures, closure percentages and unresolved effects.
  Successful recovery refreshes the lesson and search state.
- Recorded replay with stage navigation and import of the cold-runner’s
  `raw_redacted.json` and `summary.json`. Files remain in browser memory.
  Malformed decisions/probes and apparent credential-bearing artifacts are rejected.
- A bundled example generated from actual disposable SQLite execution using an
  explicitly deterministic provider. Initial private episode and lesson counts
  were measured from the empty database. It is labelled recorded and simulated.
- Actual effective provider/model labels and the received model-response history.
  Different responding models remain visible. No failure cause is inferred from
  a model change alone.
- Separate recorded population and transfer-safety studies in Evaluation Center,
  with denominators, cold-agent and diagnostic-work metrics, gate coverage,
  limitations, methods and JSON downloads.

The replay and transfer pages have page-specific Help. The full navigation tour
retains its existing six-area structure. The approved color palette is preserved.

## Safety finding and correction

The local safety rerun initially scored evidence-bounded transfer at 7/8.
Scenario 4 exposed two issues:

1. Requiring performance checked the measured improvement flag without requiring
   an independently supported PERFORMANCE claim in the contract.
2. The scenario used lifecycle status as a proxy for transfer authorization.

The applicability check now requires both an improved measurement and a supported
performance claim when performance is requested. The benchmark scenario now runs
the actual gate and records its decision. A correctness-supported lesson can
retain its valid correctness status while being denied optimization transfer.
No claim or lesson status is silently rewritten to obtain a passing result.
The frozen datasets and their expected labels were retained.

The audited safety rerun scored evidence-bounded transfer 8/8. Its ablations scored
5/8 without contracts, 7/8 without the probe gate and 7/8 without lineage recovery.
Current TrustMemory scored 5/8 on this local run. The earlier local 7/8 result is
retained under ignored `data/research/transfer-safety/`; the audited run is under
`data/research/transfer-safety-audited/`.

## Interpretation of write overhead and abstention

A direct transfer within a known evidence boundary and a counterfactual probe are
separate authorization paths. The probe applies a 1.50x write-overhead budget for
read-heavy tasks and 1.10x for write-heavy tasks. Application feedback reporting
1.747x overhead therefore cannot be summarized as having passed every probe
limit. The UI displays observed measurements and saved probe budgets separately.

The gate controls shared-lesson delivery. An agent may still independently execute
a permitted typed action when no shared lesson is applied. The bundled recorded
wrong-workload example does this and labels the missing shared-lesson attribution.
Its executed-action count differs from the teammate’s particular Groq recording.
The UI never derives application solely from delivery or forces a zero-action
count to match that earlier demonstration.

## Local population results

The fresh four-policy rerun executed 576 tasks, 144 per policy. All four policies
scored 119/144 task success on this machine. Beneficial transfer was 0/144 without
sharing, 16/144 unchecked, and 47/144 for both current TrustMemory and
evidence-bounded transfer. Negative transfer was 82/132 unchecked and 0/95 for both
verified policies. These measurements differ from the teammate’s earlier Windows
run. The public report contains the actual local results and environment metadata.
There is no local population task-success advantage to claim for the new gate.
The population schedule records no probe/abstention coverage, so the eight-scenario
safety study is presented separately.

## Validation

- Full merged backend regression suite after the safety correction: **807 passed**,
  three existing warnings, 79.32 seconds.
- Frontend unit suite: **21 passed**.
- TypeScript and production build passed.
- Existing browser regression: 42 route/viewport checks and twelve real SQLite
  workflows passed, including tour, mobile navigation and reduced motion.
- New transfer browser suite passed at 320, 390, 768, 1024, 1440 and 1920 pixels.
  It checks live decisions, recorded replay, malformed-artifact rejection,
  page-specific Help, research views, no replay POST requests, an injected 403
  error and actual revocation/recovery of a disposable seeded lesson.
- Real Qwen3.5 9B execution passed through the merged gate and frontend, producing
  a VERIFIED lesson in **137.5 seconds**. It used actual Ollama inference.
- Fresh four-policy and transfer-safety studies were executed against SQLite.
  Their planners are deterministic. They do not establish live LLM population gains.

The previously completed twelve-case Groq-only matrix is documented separately
in `docs/member3/GROQ_LIVE_VALIDATION.md`. This phase did not repeat that entire
live Groq matrix after the newest gate merge. The teammate’s cold live Groq run
is reference evidence for commit `73a1c98`; its original raw files were not attached.

## Replay assets and remaining external work

The exact teammate recording with the reported 9.88x speedup and Beta 20B model
cannot be reconstructed from the prose handoff. Import its genuine redacted
artifact files through Recorded replay when they are supplied. The bundled
example is a separately measured deterministic SQLite recording and is labelled
accordingly. Its reproduction script is `scripts/record_transfer_demo.py`.

The completed work is on `feat/ui`. Final promotion to the submission/default
branch and the demo video remain release activities for the team.

## Reproduce and review

Preview: `http://127.0.0.1:5192/?page=transfer`.
Research results are under Evaluation → Population and transfer-safety research.
The local-model backend is on port 8012. Browser validation used a separate real
SQLite backend on port 8015 and did not reset existing user memory.

```bash
.venv/bin/python -m pytest backend/tests --tb=short
node --test frontend/tests/experience/*.test.ts frontend/tests/memory/*.test.ts
npm --prefix frontend run build
.venv/bin/python scripts/ps12_four_policy_benchmark.py --output data/research/four-policy-new
.venv/bin/python -m backend.app.evaluation.transfer_safety --output data/research/safety-new
.venv/bin/python -m scripts.record_transfer_demo --output /tmp/recorded-transfer.json
```

See `frontend/tests/experience/README.md` for browser-test configuration and the
explicitly destructive test-only recovery step. Public research JSON files contain
reviewed recorded outputs. Generate into a separate directory and review before
replacing them. Timing and generated lesson identifiers can vary between runs.
