# Member 3 integrated backend

## Local installation and startup

From the repository root, create a Python 3.11+ virtual environment and install the project with `python -m pip install -e '.[dev]'`. On macOS/Linux, start the local API with:

```sh
DEPENDENCY_MODE=live LLM_PROVIDER=fake MEMORY_API_AUTH_MODE=disabled python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

This uses the existing deterministic provider and real SQLite memory and verification. The provider remains labelled simulated. Production uses configured live model credentials and authenticated memory access. `MEMORY_DB_PATH` and `VERIFICATION_EVIDENCE_PATH` configure separate durable stores.

Start the existing frontend from `frontend/` with `npm ci` then `npm run dev`. Its original PostgreSQL demo payloads are designed for the simulated adapters. Use the SQLite JSON examples in `docs/member3/examples/` with the actual mode endpoints or the editable workbench payloads.

## Validation

```sh
python -m pytest backend/tests
python -m pytest backend/tests/verification/test_live_modes.py -v
python -m backend.app.evaluation --output data/evaluation
```

The real integration test checks all three mode routes, evidence references, persistent memory, an applied lesson by cold Agent Beta, and wrong-workload exclusion. The verification and sandbox suites exercise all four action families, positive/negative workloads, lock bounds, cache mutation, schema validation and isolation. The benchmark uses a deterministic diagnostic planner with real database operations and exports raw and summary results. See the verification and evaluation documents for policy and measurement details.

The live adapter connects to the same `MemoryServices` instance used by HTTP memory routes. The application retains the previous fake configuration as the default for compatibility. Select `DEPENDENCY_MODE=live` explicitly. The backend supports a SQLite fixture catalogue; arbitrary general-purpose SQL and unsupported claims are rejected or left for review. The current frozen report format cannot encode a narrower scope directly, so inconclusive coverage remains under review.
