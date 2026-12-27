# Frontend experience tests

Run the TypeScript example and memory helpers with `node --test tests/experience/*.test.ts tests/memory/*.test.ts`. Build all entry points with `npm run build`. For the browser smoke test, start the app with real local SQLite memory and verification and local development authentication. Set `TRUSTMEMORY_PREVIEW_URL` if the frontend runs on a different port, and use `node tests/experience/browser-smoke.mjs` with Playwright installed or `PLAYWRIGHT_MODULE` pointing to a bundled Playwright entry module.

## Butter-yellow interface validation

The responsive browser suite checks seven routes at 320, 390, 768, 1024,
1440 and 1920 pixels, the interface tour, mobile navigation, reduced motion,
and all 12 action/mode workflows with real SQLite services. Use a deterministic
provider with real memory/verifier services for repeatable integration tests.

Set TRUSTMEMORY_PREVIEW_URL to the frontend (default http://127.0.0.1:5191)
and TRUSTMEMORY_TEST_API to that real test API (default http://127.0.0.1:8000).
Only /api/v1 requests are proxied by the test. PLAYWRIGHT_MODULE may point
to an installed Playwright module. Run node tests/experience/browser-smoke.mjs.
The ordinary preview can remain connected to the live Groq backend separately.

The six-area navigation tour has a dedicated browser regression at
tests/experience/navigation-tour.browser.mjs. It checks all 14 steps at desktop
and phone sizes, cross-page Back, retained task input, refresh/resume, Finish,
Skip and restarting from Help. Use the same preview and Playwright settings.

Page-specific Help is covered by contextual-help.browser.mjs. It checks that
Help stays on each of the six current routes, performs no POST requests, and
finishes locally. It also checks collapsed lesson headings, open/close behavior,
conflict-filter alignment, sequential SVG arrows, replay, and reduced motion
at desktop and phone sizes. The Start-page tour remains a separate full tour.

Run `declutter.browser.mjs` with the same environment to check the absence of
redundant footers, header connection settings and Escape dismissal, and explicit
local-model selection at 320, 390 and 1440 pixels. This test does not submit LLM
requests. Use the live matrix for actual inference validation.

For optional actual Qwen inference, start `python3 scripts/launch_ollama.py --port 8012`
and a Vite preview targeting that backend. Run `ollama-live.browser.mjs` with
`TRUSTMEMORY_PREVIEW_URL` and `PLAYWRIGHT_MODULE`. It selects local inference through
the form, submits a real index experiment, checks the Ollama model identity and
non-simulated execution, and opens its evidence tab. Allow several minutes.

## Transfer, replay and recovery checks

`transfer.browser.mjs` uses an isolated real SQLite backend. Set
`TRUSTMEMORY_TEST_API` (default port 8015), `TRUSTMEMORY_PREVIEW_URL` and
`PLAYWRIGHT_MODULE`. It seeds real Alpha/Beta workflows, checks transfer decisions,
recorded replay, malformed-artifact rejection, page-specific Help and research
views at 320, 390, 768, 1024, 1440 and 1920 pixels. It then checks a simulated HTTP
403 response followed by actual revocation/recovery of a disposable seeded lesson.
Use a dedicated test database. The test deliberately revokes its own test lesson.

The replay button loads an actual deterministic-provider SQLite recording. It
makes no model requests. Import `raw_redacted.json` and `summary.json` from
`scripts/run_final_cold_groq_mode2.py` to inspect a recorded live Groq experiment.
The teammate's exact earlier raw Groq artifacts were not included in the handoff.

Regenerate the bundled recording from the repository root with:

```bash
.venv/bin/python -m scripts.record_transfer_demo --output /tmp/recorded-transfer.json
```

Review the initial counts, provider labels and decisions before replacing the
public recording. Existing user memory is never used by this recording command.
Research reports are stored under `frontend/public/research` and are explicitly
labelled recorded deterministic studies. The population and transfer-safety
studies are separate from the original three-policy Evaluation Center benchmark.
