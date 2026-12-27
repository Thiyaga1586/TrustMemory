# Evaluation benchmark

The versioned dataset in `data/benchmark/ps12_v1.json` contains 40 labelled contributions. Each of four contradictory pairs counts as two cases. Labels describe the expected admission and claim outcomes, and are used exclusively to calculate metrics. The one malformed SQL-like identifier has no expected claim verdict because it cannot enter the canonical lesson schema.

Run from the repository root with a Python environment containing the backend dependencies:

```bash
python -m backend.app.evaluation --output data/evaluation --idempotency-key local-evaluation-1
pytest backend/tests/evaluation -q
```

A run writes `report.json` (per-case and aggregate results), `aggregate.json`, `verification.csv`, `population.csv` and `report.md`. The sibling `evidence/` directory holds a separate durable SQLite evidence store for the run. Reusing an idempotency key returns the completed report. Use a fresh key for an independent performance rerun. The dataset checksum and policy version identify the configuration. The fixed dataset has a development and holdout split. The benchmark performs no threshold tuning.

## HTTP API

- `GET /api/v1/evaluation/dataset` — dataset descriptors and checksum.
- `POST /api/v1/evaluation/run` — execute the complete synchronous benchmark with optional JSON body field `idempotency_key`.
- `GET /api/v1/evaluation/{run_id}` — persisted report.
- `GET /api/v1/evaluation/{run_id}/export/{filename}` — one of the five named output files.
- `GET /api/v1/evaluation/{run_id}/evidence/{evidence_id}` — underlying evidence linked by claim assessments.

The routes use the same API-key authentication as the collective-memory API. Starting a benchmark requires the verifier or admin role.

`TRUSTMEMORY_EVALUATION_PATH` overrides the output root. The benchmark uses a separate temporary memory database so it cannot contaminate normal agent memory.

## Experimental design

The 40-case verification experiment uses the real verifier and memory lifecycle. Both target and holdout measurements are performed by the verifier under its registered policy. Per-case outputs include actual lifecycle status, claim verdicts, evidence IDs and latency. Invalid submissions and service failures are separately counted. Service failures reduce end-to-end accuracy and are excluded from decision precision, recall and false-acceptance calculations because the verifier never reached a valid decision. Decision coverage reports that gap. Contradictory pairs include both observed statuses and whether the expected resolution was achieved.

In the matched population comparison, each task starts as a cold agent. The deterministic diagnostic planner chooses a typed operation from the observed task fault. It has the same action budget of two in all regimes. Only the shared-memory policy changes. The no-sharing regime diagnoses each problem independently. Unchecked sharing retrieves the newest schema-valid contribution matching the broad fault category and can apply out-of-scope or false advice. TrustMemory queries real collective memory, applies the selected eligible lesson and records outcomes. Every action executes in a real sandbox. A retrieved action is successful only when it completes, preserves correctness and improves the observed objective. An unsuccessful action can trigger the same diagnostic fallback as in the no-sharing regime.

The metric denominators are explicit. Transfer is successful compatible retrieval/application divided by all cold tasks. Harmful retrieval is a retrieved advice item that is incompatible or does not achieve the measured task objective, divided by retrievals. Admission of false assertions is recorded separately even if the assertion happens to recommend a helpful action. Duplicate diagnostic work counts diagnosis after an earlier successful task on the same fixture and divides by all diagnostic and action steps. Absolute counts are included. Hit@3 and MRR use compatible hand-labelled relevant contributions among experience available so far. Adaptation reports the first five-task moving window that reaches 80% success. Zero denominators are represented as null. The claim confusion matrix separately tracks missing assessments, insufficient evidence and both positive/negative decisions.

The deterministic planner makes the experiment reproducible without an external model API. It is a synthetic agent-policy comparison, with live SQLite execution and real memory, and does not measure the reasoning quality of an LLM. The sequence starts with compatible lessons; report adaptation and population success honestly even when the regimes tie. The chronological sequence is fixed and each fixture has its own data-generation seed. Timing-based metrics can vary under host load. A broader live-provider study requires a controlled model configuration and additional independently labelled tasks.

## Longitudinal population experiment (v1)

The existing frozen 40-case verification study and original population comparison remain available in every new report. The additional `expanded_population` experiment executes 48 tasks for each of three fixed schedule seeds (917, 1847 and 7103) across all three policies, for 432 actual SQLite task runs before any retry attempts. The schedule is generated independently of policy and a SHA-256 checksum is stored in the report. The first 12 tasks use four primary fixtures, then holdout variants and adverse workloads join the schedule. The task budget remains two attempted typed actions.

Alpha joins at task 1, Beta at task 13 and Delta at task 25. A **cold agent** has no private experience before its first task, although shared memory may already exist. Each policy/seed has an isolated SQLite collective memory database. Successful actions and unsuccessful attempts are stored as private episodes through the actual memory adapter. Private recall reads only the current agent's own episodes and reconstructs the observed typed action. Shared advice is considered first, then private recall or deterministic diagnosis. The no-sharing policy retains private experience but has no shared advice. Unchecked sharing takes the most recent contribution for the fault without admission or scope checks, while all executions still pass through the sandbox. TrustMemory publishes candidates, independently verifies them, retrieves through the existing scope-aware memory service and records downstream feedback. Four independently labelled external contributions (wrong fix, contradiction, stale version and incompatible workload) are injected at matching schedule positions.

The reports provide per-agent learning curves, tasks to 80% rolling success (five tasks), cold-agent success and transfer, holdout success, diagnostic and duplicate steps, action attempts, latency and harmful retrieval. Transfer requires an observed successful application of compatible knowledge authored by a different agent. Poisoned contributions never count as transfer. Repeat minima and maxima express variation across the three seeded schedules. They are not statistical confidence intervals. No token usage is reported because the planner is deterministic and does not call an LLM. The expanded population study retains the original fixture-specific scope rule; a new holdout fixture may require its own discovery before later reuse.

`python -m backend.app.evaluation --output data/evaluation` produces both experiments. JSON includes repeated per-task records, per-agent curves, publications and evidence references, and `expanded_population.csv` contains the expanded task rows. Completed synthetic population memory databases are archived beneath `data/evaluation/population_memory/<run_id>/` for reproducibility. The report and evidence read APIs accept existing run IDs. `GET /api/v1/evaluation/runs` lists recent completed runs, and `GET /api/v1/evaluation/<run_id>/export/expanded_population.csv` serves the new export. Older reports contain the original experiment only. The deterministic planner can diagnose every supported fault family, so improved population success or adaptation is not guaranteed even when knowledge transfer reduces repeated work.
