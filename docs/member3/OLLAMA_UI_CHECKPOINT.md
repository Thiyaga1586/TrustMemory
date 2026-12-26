# Ollama and UI checkpoint

## Completed

Work is committed on `feat/butter-yellow-ui`. Nothing was pushed remotely.

- Qwen3.5 9B finished downloading. Installed size is 7,639,229,431 bytes. Download digest is `d63f830f28d515fefea546f213fca7a75e9dd5176ef51a6deabc952d1c99a911`.
- Real local inference works through Ollama's native API, with thinking disabled and structured output validated by the existing contracts. Model responses are labelled `ollama`, `qwen3.5:9b`, LIVE, and non-simulated.
- Added an explicit local-model selection in advanced experiment settings for all three modes, a non-secret availability endpoint, and a no-cloud-key launcher.
- Preserved shared memory, real verification, specialist permissions, disabled-agent restrictions, and the automatic cloud-first fallback chain.
- Local and fallback-capable mode flows have a bounded five-minute overall agent budget. Individual model calls remain capped at two minutes. Full local experiments measured roughly one to three minutes on this laptop.
- Fixed malformed native-response handling and tested local model availability, server outage handling, and preservation of permissions.
- Removed redundant technical footers, the default-verified hint, the small flow caption, and duplicate connection disclosures. Moved fixture row counts into advanced settings. Header connection settings remain available and support keyboard dismissal. Scope warnings, units, sample counts and evidence remain visible where relevant.

## Verified results

All four actions were tested through all three modes with the actual Qwen model and real SQLite services. Final results are recorded in `ollama-ui-checkpoint.json`.

- 12/12 flows returned without a provider or orchestration failure.
- Eight lessons were VERIFIED, three NEEDS_REVIEW, and one QUARANTINED. These are evidence-based lifecycle outcomes, not twelve claims of successful optimization. ANALYZE did not establish its proposed benefit in every case.
- The initial index solve flow exceeded the old overall timeout. After the budget fix, the real frontend rerun passed, opened the evidence view, and produced a VERIFIED lesson in 131.52 seconds. Screenshot is `/tmp/trustmemory-ollama-live-result.png`.
- Complete backend regression run passed with **773 tests** in 275.60 seconds. Eight subsequently added tests also passed in focused runs. A final combined run containing those additions was started but had not finished at this checkpoint.
- Frontend unit tests: **19 passed**. TypeScript and production build passed.
- Browser checks passed across **42 route/viewport combinations**, including 320, 390, 768, 1024, 1440 and 1920 widths. Twelve deterministic-provider workflows used real SQLite memory and verification. Full navigation tours, page-specific Help, animation replay, reduced motion, collapsed lessons and conflict layouts passed on desktop and phone.
- Dedicated cleanup/settings/local-selection browser checks passed at 320, 390 and 1440 pixels.
- Controlled benchmark reproduced **40/40 correct verification decisions**, **0/26 false acceptances**, and no service errors. Expanded population evaluation included 432 tasks. Task success remained tied at 119/144 for each regime. TrustMemory recorded 47/144 transfers and 0/95 harmful retrievals, compared with unchecked sharing's 16/144 transfers and 82/132 harmful retrievals. Cold-agent transfer was 5/9 versus 3/9 unchecked. This benchmark uses the deterministic planner, not the live Qwen model.

## Follow-up verification

- The combined pre-merge run completed with **781 passed**, 3 warnings, in 173.43 seconds.
- The cloud-outage fallback smoke test passed. Both hosted routes received injected HTTP 429 responses, followed by a real Qwen3.5 9B inference in 52.33 seconds. This establishes local fallback behavior under simulated cloud failure.
- After merging `integration/backend-final-integration` into `feat/ui`, the full backend suite passed **797 tests** with 3 warnings. The frontend production build and the real Ollama fallback smoke test passed again.

## Still pending

- Fresh live Groq connectivity has not been verified in this phase. Port 8011 was unavailable when checked. Groq requires a configured API key and running backend. The local-only backend on port 8012 does not require a cloud key.
- Live Groq validation can be run when the cloud backend is available. Keep credentials in the launcher prompt or environment and avoid putting them in reports.

No further UI or local-inference implementation blocker is known from the completed checks. Arbitrary future prompts, sustained concurrent LLM load and every possible failure are not covered by these results. Local inference is considerably slower than hosted inference. Do not advertise guaranteed latency or universal optimization gains.

## Preview and resume

- Preview: http://127.0.0.1:5192/
- Local-only backend: http://127.0.0.1:8012/
- Ollama: http://127.0.0.1:11434/
- Deterministic provider with real SQLite services for repeatable browser tests: port 8013.

Existing preview/server processes were left available. Ollama's test queue was cleared by restarting its server. No models or existing user data were deleted. Runtime experiment files remain locally under ignored `data/ollama-*/` directories.

From the repository root, resume with:

```bash
tail -30 /tmp/tm-all-final-781.txt
.venv/bin/python -m scripts.validate_ollama_fallback
```

If services need restarting:

```bash
python3 scripts/launch_ollama.py --port 8012 --reload
VITE_API_TARGET=http://127.0.0.1:8012 npm --prefix frontend run dev -- --host 127.0.0.1 --port 5192
```

For a fresh complete live matrix, allow several minutes and keep local requests sequential:

```bash
.venv/bin/python scripts/live_matrix.py --url http://127.0.0.1:8012 --provider-route local --pace 0 --output data/ollama-next-run
```

`--resume` reuses completed failure-free cases within the selected output directory. Prefer a new directory when changing the model or policy. The final twelve-case summary in `data/ollama-clean-run` includes the genuine frontend retest that replaced the old index timeout.

Frontend browser scripts are documented in `frontend/tests/experience/README.md`. The optional `ollama-live.browser.mjs` performs a real local-model frontend execution. Set `PLAYWRIGHT_MODULE` to an installed Playwright module and `TRUSTMEMORY_PREVIEW_URL` as needed.

## Final merged application readiness check

The responsive browser smoke suite was rerun after the backend merge and passed
42 responsive route/viewport checks and all twelve real SQLite workflows.
The local Ollama backend health endpoint returned LIVE with simulated dependencies
false. The merged backend suite remains 797 passing tests, and the real Ollama
fallback smoke test passed in 52.33 seconds.

Fresh Groq validation remains blocked by unavailable credentials and an
unresponsive port 8011. No credential was present in the current environment or
local environment files. The attempt to open Terminal for private entry returned
an AppleEvent timeout. This does not establish whether a key exists elsewhere on
the user's computer. The local application can be reviewed on port 5192.
