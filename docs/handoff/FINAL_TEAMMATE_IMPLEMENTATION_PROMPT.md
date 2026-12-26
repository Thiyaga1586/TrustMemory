# TrustMemory final teammate handoff prompt

Copy the prompt below into the coding agent working in your own TrustMemory checkout.

---

You are responsible for completing TrustMemory’s final integration, recorded Groq demonstration, live verification and release preparation. Perform the remaining work and provide reproducible evidence. Preserve the implemented frontend and backend. Explain technical decisions clearly enough for student developers.

## 1. Establish the actual checkout

Repository https://github.com/Thiyaga1586/TrustMemory

The completed frontend and integration work is pushed to `feat/ui`. At this handoff, its latest commit is `4a6c38ffa72e33af2a6b45586f30cd32f205d757`.

The canonical backend branch is `integration/backend-final-integration`. Its revision `73a1c9811a24e89a32a5d485f08876eded6a37e2` was merged into `feat/ui`. Recheck current remote heads because teammates may have pushed subsequent changes.

Read applicable AGENTS.md instructions. Inspect working-tree changes, branch history, dependency declarations and current API contracts. Fetch remote references. Preserve local work and create an appropriate final integration branch if necessary. Do not reset or force-push.

Compare branch ancestry before merging. Integrate the latest `feat/ui` into the agreed integration branch while preserving any newer backend work. Do not replace the frontend with an older copy. Resolve conflicts by understanding both implementations.

Commit each coherent change separately. Push the completed work to the agreed integration or review branch. Prepare a PR for final review. Promotion to main, changing the default branch, deployment and public submission should follow the repository owner’s release authorization. Complete all reviewable work before requesting any required final approval.

## 2. Understand what is already implemented

TrustMemory records agent experience, independently verifies candidate lessons against controlled SQLite fixtures, applies memory lifecycle rules, and authorizes compatible reuse through an evidence-bounded transfer gate.

The existing implementation includes:

- Real SQLite fixtures and four typed actions — create_index, analyze_table, retry_with_backoff and cache_read_query.
- Three modes — verify a lesson, solve and verify, and verify with a curated runbook.
- Independent verification, claim assessments, persistent evidence and authoritative memory lifecycle transitions.
- Live Groq, optional real Ollama/Qwen3.5 9B inference, explicit local selection and automatic hosted-to-local fallback.
- Shared lineage persistence across provider-specific service construction.
- Mode 2 candidate discovery, applicability checks, controlled probes and actual authorization before lesson delivery.
- Separate delivery and decision receipts, application feedback, revocation and recovery.
- React/TypeScript frontend with Start, Workspace, Knowledge, Verification, Conflicts and Evaluation.
- Butter-yellow visual design, page-specific Help, restrained animation, responsive layouts and expandable technical evidence.
- Knowledge-transfer view at `/?page=transfer`, a Transfer tab in experiment results, applicability details in Knowledge Explorer and curator recovery controls.
- Recorded replay, import of cold-runner artifacts and an explicitly labelled deterministic-provider SQLite example.
- Separate recorded population and transfer-safety research reports with denominators and limitations.
- Actual effective model labels and received-response model history. Never imply that every call used one model when recorded responses differ.

Preserve these integration fixes:

1. ExtractionResponse rejects duplicate claim IDs before draft construction, allowing the bounded response-repair loop to handle invalid output.
2. Explicit Groq-only validation cannot silently use Ollama. Its bounded retry configuration is copied without changing ordinary fallback timing.
3. Optimization transfer that requires performance needs both measured improvement and a supported PERFORMANCE claim.
4. Probe read responses exclude reusable experiment payloads. New probes record their actual overhead budget. Old probes may legitimately lack it.
5. Successful curator recovery refreshes lesson details and search state. Permission failures never appear as successful recovery.

Read these project documents:

- `docs/integration/UI_BACKEND_HANDOFF_REVIEW.md`
- `docs/member3/GROQ_LIVE_VALIDATION.md`
- `docs/member3/OLLAMA_UI_CHECKPOINT.md`
- `frontend/tests/experience/README.md`
- `docs/demo/final_judge_demo.md`
- `docs/evaluation/live_mode2_transfer_evidence.md`

Historical results in different documents describe different revisions and environments. Reconcile them rather than presenting them as one experiment.

## 3. Obtain the exact recorded Groq artifacts

Retrieve these two files from the same successful fresh-database Groq experiment:

- `raw_redacted.json`
- `summary.json`

The cold runner normally saves them under `data/evaluation/final-live-groq-evidence-bounded/`.

The raw file contains Alpha, positive Beta, wrong-workload and holdout results, plus the contract. The summary contains initial counts, source revision, model metadata, decisions, feedback and lineage.

Verify their lesson IDs, versions, task IDs and source experiment agree. Never pair files from different runs. Remove credentials and unrelated private data before sharing. Preserve relevant measurements and provenance.

For recorded probe charts, optionally include a `probes` dictionary inside summary.json keyed by probe ID. Values should match CounterfactualProbeResult, including baseline/candidate median milliseconds, speedup, overhead ratio, saved overhead budget where available, correctness, conclusiveness, final decision and rationale. Exclude evidence_payload. Do not invent missing measurements or retrofit an assumed budget.

Import both files together through Workspace → Inspect knowledge transfer → Recorded replay → Experiment artifacts. Confirm the UI shows the actual Alpha/Beta models, exact lesson/version, starting counts and gate decisions. Test all four replay stages.

The earlier reported 9.88x Groq result is a single measured execution. Its exact raw artifacts were unavailable in the UI author’s checkout. The bundled public example is a separately measured deterministic-provider SQLite recording. Keep those sources clearly distinguished.

If a bundled live Groq replay is desired, review the original files, add an explicitly labelled selection alongside the deterministic example and test it. Do not overwrite the deterministic example with live data under misleading labels. Browser replay must issue no model calls or mutation requests.

## 4. Run fresh live checks on the final merged revision

Use a separate database and evidence directory for cold-start experiments. Preserve normal user memory. Record the final source commit and environment. Do not reuse an old lesson while claiming a fresh-database transfer.

Use `scripts/launch_groq.py` for hidden key entry. Never put keys in source, screenshots, reports, command-line arguments or Git. A fresh machine requires its own configured credentials. Ollama is optional and requires a reachable server with the selected model for local inference.

Inspect the cold runner’s prerequisites and CLI:

```bash
python3 scripts/launch_groq.py --port 18021
python3 scripts/run_final_cold_groq_mode2.py --base-url http://127.0.0.1:18021 --output data/evaluation/final-live-groq-current
```

Use the project virtual environment and platform-equivalent Python command. Configure MEMORY_DB_PATH and VERIFICATION_EVIDENCE_PATH to dedicated fresh paths before starting the server. Confirm the runner’s initial episode and lesson counts are genuinely zero.

Verify:

- Alpha produces a candidate and real independent verification.
- Cold Beta receives an authorized exact lesson version and records actual application and feedback.
- Wrong-workload knowledge is withheld.
- Unknown conditions trigger the applicable probe or abstention path.
- Delivery, use, executed actions and feedback remain separate observations.
- Recorded provider/model metadata and simulation flags are accurate.
- Revocation/recovery operates against dedicated test data and records unresolved effects honestly.

The transfer gate controls shared-lesson delivery. An agent may independently execute a permitted action without applying shared memory. Do not force zero action counts to reproduce an earlier run. Display the actual outcome and attribution.

Also run the twelve Groq-only action/mode cases against the final merged backend:

```bash
python3 scripts/live_matrix.py --url http://127.0.0.1:18021 --provider-route groq --pace 65 --output data/live-matrix/final-release-groq
```

Use --resume in the same output directory for failed attempts after cooldown. Keep original failure evidence. Rate limits can require additional waiting. A completed flow can legitimately return NEEDS_REVIEW or QUARANTINED. Never weaken verification rules to obtain VERIFIED.

If relevant to the release environment, run:

```bash
python3 -m scripts.validate_ollama_fallback
```

This injects hosted HTTP 429 failures and uses actual local inference. Describe the hosted failures as simulated. Normal tests should remain independent of cloud credentials.

## 5. Reconcile evidence and claims

On the UI author’s machine, the final backend suite passed 807 tests, frontend unit tests passed 21, production build passed, the existing browser suite passed 42 route/viewport checks and twelve real SQLite workflows, and new transfer/replay/recovery checks passed six widths from 320 to 1920 pixels. A real Qwen frontend run passed in 137.5 seconds.

A prior Groq-only matrix passed all twelve flows with nine VERIFIED, two NEEDS_REVIEW and one QUARANTINED. That matrix preceded the newest backend gate merge, which is why final merged Groq validation remains part of your work.

The fresh local four-policy study executed 576 tasks. All policies scored 119/144 task success. Beneficial transfer was 0/144 without sharing, 16/144 unchecked, and 47/144 for both verified policies. Negative transfer was 82/132 unchecked and 0/95 for both verified policies. These differ from the earlier teammate environment. Do not substitute one machine’s results for another’s.

The first local safety rerun scored 7/8. The audit found the missing supported-performance check and the scenario’s lifecycle-status proxy. After correction, evidence-bounded scored 8/8, current TrustMemory 5/8, and ablations 5/8 without contracts, 7/8 without probes and 7/8 without lineage recovery. Frozen datasets and labels were retained.

Keep population evaluation separate from this small mechanism study. Report ties and uncertainty. Strict retrieval may exclude incompatible candidates before gate evaluation, so population success alone does not demonstrate probe or abstention coverage.

Display write overhead alongside query speedup. A direct application’s feedback and a counterfactual probe have different acceptance paths. The saved probe budget governs that probe. Do not label all safety dimensions passed merely because feedback says IMPROVED.

## 6. Complete final regression and clean setup

Use an isolated environment and install the declared project dependencies. Verify commands against the checkout and use platform-equivalent executable paths:

```bash
python3 -m pytest backend/tests --tb=short
node --test frontend/tests/experience/*.test.ts frontend/tests/memory/*.test.ts
npm --prefix frontend run build
```

Run browser-smoke.mjs, navigation-tour.browser.mjs, contextual-help.browser.mjs, declutter.browser.mjs and transfer.browser.mjs as appropriate. Configure PLAYWRIGHT_MODULE, TRUSTMEMORY_PREVIEW_URL and TRUSTMEMORY_TEST_API. Read the browser-test README first. Transfer browser testing deliberately revokes its own seeded lesson and requires a dedicated test database.

Check desktop and mobile, deep links, Help, replay import, malformed artifacts, unavailable services, authorization errors, live evidence, recovery and JSON downloads. Ensure blocked reusable instructions are not delivered to AgentRuntime or rendered as received knowledge. Preserve keyboard access and reduced-motion behavior.

Test a fresh clone/setup of the agreed release revision. Confirm backend startup, frontend proxy configuration, health, fixtures and a main user journey. Remove accidental machine-specific paths from production setup. Do not silently substitute fake providers during live verification.

## 7. Deliver a concrete release handoff

Provide:

- Final branch and commit IDs, with confirmation that both latest UI and backend work are included.
- Reviewed Groq replay assets and their exact source run.
- Fresh cold-start and twelve-case live Groq results, including retries and limitations.
- Final regression/build/browser results with exact commands.
- Setup and startup instructions that work from a clean checkout.
- A concise demo procedure covering discovery, independent verification, direct transfer, probe/abstention and recovery.
- A clear list of external requirements and any remaining failed or unverified checks.
- Committed documentation and a reviewable PR into the agreed integration/release branch.

Keep all credentials out of commits and artifacts. Preserve the current UI design and functionality. Do not add unrelated research algorithms or rewrite the architecture. Before submission, obtain the owner’s approval for any pending main/default-branch promotion and verify the resulting public entry point. Prepare the demo video and disclosure materials according to the current official event requirements, checking those requirements directly rather than relying on historical prose.
