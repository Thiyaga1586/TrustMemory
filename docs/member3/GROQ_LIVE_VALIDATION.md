# Live Groq verification

The running Groq backend on port 8011 completed all four remediation actions
through all three application modes using real SQLite services.

The final matrix used the explicit `groq` route, which selects the configured
Groq primary adapter and permits no Ollama fallback. The selected model was
`openai/gpt-oss-120b`. Mode 1 used free-text lesson extraction, Mode 2 used actual
agent reasoning and result interpretation, and Mode 3 used curated runbooks and
Gamma review. Provider metadata for extraction and agent runs confirmed the model.
The Groq-only route guarantees the same configured primary adapter for Gamma.

| Action | Verify lesson | Solve and verify | Runbook verification |
|---|---|---|---|
| create_index | VERIFIED | VERIFIED | VERIFIED |
| analyze_table | NEEDS_REVIEW | QUARANTINED | NEEDS_REVIEW |
| retry_with_backoff | VERIFIED | VERIFIED | VERIFIED |
| cache_read_query | VERIFIED | VERIFIED | VERIFIED |

All twelve final workflows returned HTTP 200 with no provider or orchestration
failure. ANALYZE outcomes reflect uncertain or unsupported optimization claims.
The verifier retained authority over admission. No result was forced to VERIFIED.

## Failures found and fixed

- A real extraction repeated a claim ID. Uniqueness is now checked in
  `ExtractionResponse` before draft construction, allowing the existing bounded
  structured-response repair loop to reject and repair duplicate IDs. The trusted
  output prompt also specifies unique claim IDs. Claims are never silently dropped
  or renamed.
- Groq returned HTTP 429 during second model calls in solve-and-verify. Added an
  explicit Groq-only route for validation and enabled two bounded adapter retries
  on a configuration copy. Direct-route retries have a minimum 15-second cooldown
  and honor numeric Retry-After delays up to 60 seconds. The ordinary automatic
  fallback chain retains its original configuration and timing.

The initial automatic-routing matrix included genuine Ollama fallback. It is
retained locally and is excluded from the final Groq-only results. Failed attempts
were retried after cooldown. The final summary includes successful retained cases
and successful reruns. This is an integration check, not a first-attempt success
rate or performance benchmark.

## Reproduce

Start `python3 scripts/launch_groq.py --port 8011 --reload` and enter the key
privately. From the repository root, run:

```bash
.venv/bin/python scripts/live_matrix.py --url http://127.0.0.1:8011 --provider-route groq --pace 65 --output data/live-matrix/groq-new-run
```

Use `--resume` with the same output directory to retain completed failure-free
cases when retrying a provider rate limit. Use a fresh directory after changing
models or verification policy. Provider quotas may require additional cooldown.
No credentials are written into this report or the committed summary.

The reviewed twelve-case summary is `groq_live_validation.json`. Full runtime
responses remain in ignored `data/live-matrix/groq-only-final/`.

## Regression verification

The complete backend suite passed **800 tests**, with three existing warnings,
in 74.02 seconds after the fixes. Coverage includes direct-route retry timing,
unchanged fallback configuration, duplicate claim rejection, local provider
selection, all existing sandbox actions, memory services and transfer safeguards.
