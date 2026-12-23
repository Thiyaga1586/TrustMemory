# TrustMemory

**Evidence-gated collective intelligence for AI agents.**

TrustMemory lets specialist agents accumulate reusable knowledge from execution traces
without blindly trusting each other. Every lesson contributed by an agent starts as an
untrusted **candidate**. Only the independent verification engine and the collective
memory lifecycle service can promote it to a shared, verified lesson.

```
AGENT EXECUTION -> EXECUTION TRACE -> EXPERIENCE EXTRACTION -> STRUCTURED LESSON DRAFT
      -> COLLECTIVE MEMORY CANDIDATE -> INDEPENDENT VERIFICATION -> EVIDENCE-BACKED VERDICT
      -> COLLECTIVE MEMORY LIFECYCLE -> SCOPE-AWARE RETRIEVAL -> KNOWLEDGE TRANSFER
```

## Ownership

| Area | Owner |
| --- | --- |
| Agent contracts, agent runtime, model provider, orchestration, modes 1-3, agent APIs, Agent Workspace UI | **Member 1** (`feat/agent-orchestration`) |
| Collective memory, SQLite repository, retrieval (FAISS/BM25), lifecycle, trust/freshness, Knowledge Explorer | Member 2 |
| Independent sandbox, fixture execution, verification engine, benchmark, Verification Lab | Member 3 |

Member 1 talks to Members 2 and 3 **only through ports** (`backend/app/ports/`) and the
shared contracts (`backend/app/contracts/`). Deterministic fake adapters are provided for
local development and tests and are always labelled as simulated.

## Quick start (Windows PowerShell)

```powershell
cd D:\Workspace\TrustMemory
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

# backend (default: deterministic fake provider + fake M2/M3 adapters)
uvicorn backend.app.main:app --reload --port 8000

# frontend
cd frontend
npm install
npm run dev
```

Then open <http://localhost:5173>. API docs: <http://localhost:8000/docs>.

## Documentation

- [Member 1 docs index](docs/member1/README.md)
- [Repository audit](docs/member1/repository_audit.md)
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
