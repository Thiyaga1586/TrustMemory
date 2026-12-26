# TrustMemory Integrated Backend — Runbook (Windows AMD64)

## 1. Prerequisites

- Windows AMD64 with PowerShell 5.1+
- Python 3.11+ (project `.venv` uses Python 3.13.5 with SQLite 3.49.1)
- Node.js 24+ and npm 11+ (for the React/TypeScript frontend)
- Optional: Groq API key (for live LLM reasoning) and/or local Ollama with `qwen3.5:9b`

## 2. Install Dependencies

```powershell
Set-Location D:\Workspace\TrustMemory
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix frontend ci
```

## 3. Start Backend

### Option A — Real SQLite memory & verification + deterministic offline provider
```powershell
$env:DEPENDENCY_MODE="live"
$env:LLM_PROVIDER="fake"
$env:MEMORY_API_AUTH_MODE="disabled"
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8011 --reload
```
*(Memory persists at `data/memory/trustmemory_memory.sqlite3`; verification evidence persists at `data/verification/evidence.sqlite3`. Provider is explicitly labelled `FAKE`.)*

### Option B — Real SQLite memory & verification + Live Groq (+ optional local Ollama fallback)
```powershell
.\.venv\Scripts\python.exe scripts/launch_groq.py --port 8011 --reload
```
Prompts privately for `LLM_API_KEY` (never written to disk). Fallback chain when `LLM_FALLBACK_ENABLED=true`: `openai/gpt-oss-120b` → `openai/gpt-oss-20b` → local Ollama `qwen3.5:9b` (only if reachable and model present).

### Option C — Development fake mode (Member 1 defaults)
```powershell
.\scripts\member1\run_backend.ps1 -Port 8011 -Reload
```

## 4. Start Frontend

```powershell
$env:VITE_API_TARGET="http://127.0.0.1:8011"
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5191
```

Open `http://127.0.0.1:5191`. API docs: `http://127.0.0.1:8011/docs`.

## 5. Run Verification & Evaluation

```powershell
# Full backend tests (run sequentially — SQLite timing tests are CPU-sensitive)
.\.venv\Scripts\python.exe -m pytest backend/tests -ra

# Frontend tests & production build
node --test frontend/tests/experience/examples.test.ts frontend/tests/memory/conflictFormat.test.ts frontend/tests/memory/format.test.ts
npm --prefix frontend run build

# Isolated cold-start Alpha-to-Beta transfer experiment (real SQLite M2+M3)
.\.venv\Scripts\python.exe scripts/cold_transfer_experiment.py --output data/evaluation/live-cold-transfer

# Reproduce deterministic 40-case + 432-task SQLite benchmark (writes new directory)
.\.venv\Scripts\python.exe -m backend.app.evaluation --output data/evaluation/repro-run
```
