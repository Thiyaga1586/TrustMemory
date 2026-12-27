# Integration Dependencies (Member 2 & Member 3 Boundaries)

Member 1 integrates with Members 2 and 3 **exclusively** through typed synchronous
`Protocol` ports in `backend/app/ports/` and frozen v1.0.0 Pydantic contracts in
`backend/app/contracts/`.

Production implementations owned by Members 2 and 3 are **not** included in this branch.
When `DEPENDENCY_MODE=live`, `build_container(settings, memory=..., verifier=...)`
requires real adapters to be injected explicitly; otherwise startup fails with
`ConfigError`.

## Required Member 2 Port — `MemoryPort`

File: `backend/app/ports/memory_port.py`
Fake double in this branch: `backend/app/adapters/memory/fake_memory_client.py` (`FakeMemoryAdapter`)

Exact Python signatures required:

```python
class MemoryPort(Protocol):
    def retrieve_lessons(self, query: RetrievalQuery) -> RetrievalResponse: ...
    def build_starter_pack(self, agent_id: str, task: TaskContext) -> StarterPack: ...
    def record_experience(self, experience: ExperienceRecord) -> ExperienceReceipt: ...
    def publish_candidate(self, draft: LessonDraft, idempotency_key: str) -> LessonRecord: ...
    def get_lesson(self, lesson_id: str, version: int | None = None) -> LessonRecord: ...
    def apply_verification_report(self, report: VerificationReport) -> LessonRecord: ...
    def record_outcome(self, feedback: OutcomeFeedback) -> OutcomeReceipt: ...
    def describe(self) -> DependencyDescriptor: ...
```

Member 2 obligations:
- Store private episodic experiences (`Visibility.PRIVATE`) separately from shared lessons.
- `publish_candidate` must be idempotent per `idempotency_key` and must return `lifecycle_status = CANDIDATE`.
- `apply_verification_report` is the **sole** transition path to `VERIFIED`, `CONDITIONAL`, `NEEDS_REVIEW`, `QUARANTINED`, or `DEPRECATED`; reject stale `lesson_id`/`lesson_version`/`policy_version` with `PortConflictError`.
- `retrieve_lessons` and `build_starter_pack` must not implicitly widen filters and must explain excluded lessons.
- Live adapter must return `memory_mode=ProviderMode.LIVE`, `is_simulated=False` in responses and `describe()`.
- Raise `PortError` subclasses (`PortUnavailableError`, `PortTimeoutError`, `PortConflictError`, `PortNotFoundError`, `PortValidationError`) on failures.

## Required Member 3 Ports — `VerifierPort` & `ActionExecutorPort`

Files: `backend/app/ports/verifier_port.py`, `backend/app/ports/action_executor_port.py`
Fake doubles in this branch:
- `backend/app/adapters/verification/fake_verifier_client.py` (`FakeVerifierClient`)
- `backend/app/adapters/verification/fake_action_executor.py` (`FakeActionExecutor`)

Exact Python signatures required:

```python
class ActionExecutorPort(Protocol):
    def execute_action(
        self,
        task: TaskContext,
        action: ActionSpec,
        run_id: str,
        idempotency_key: str,
    ) -> ToolExecutionResult: ...
    def describe(self) -> DependencyDescriptor: ...

class VerifierPort(ActionExecutorPort, Protocol):
    def verify_lesson(self, lesson: LessonRecord, policy_version: str) -> VerificationReport: ...
    def verify_with_runbook(
        self,
        task: TaskContext,
        lesson: LessonDraft | LessonRecord | None,
        runbook: RunbookReference,
    ) -> RunbookVerificationResult: ...
    def describe(self) -> DependencyDescriptor: ...
```

Member 3 obligations:
- Execute only typed, allow-listed `ActionSpec` instances (`create_index`, `analyze_table`, `retry_with_backoff`, `cache_read_query`) in an isolated sandbox — never arbitrary SQL/code.
- Reject actions whose `fixture_id` or `database_engine` mismatches `task`.
- Enforce idempotency per `idempotency_key` so retries never duplicate mutations.
- Bind every `VerificationReport` to the exact `lesson_id`, `lesson_version`, and `policy_version`, assessing every claim exactly once.
- Live adapter must return `verifier_mode=ProviderMode.LIVE`, `is_simulated=False` (production fails closed on any `FAKE`/`is_simulated=True` report).

## Fake vs Live Behaviour

| Concern | `FAKE` adapter (Member 1 dev/test) | `LIVE` adapter (Members 2 & 3) |
| --- | --- | --- |
| Persistence | In-memory dicts/lists, reset on restart | SQLite / durable repository (M2) |
| Action execution | Simulated deterministic latencies, no DB | Isolated SQLite fixture sandbox (M3) |
| Verification | Deterministic scenarios (`supported`, `contradicted_claims`, `insufficient_evidence`, `conditional`, `verifier_unavailable`, `verifier_timeout`, `verifier_invalid_report`, `verifier_stale_version`, `verifier_stale_policy`) | Independent baseline vs candidate sandbox runs + evidence (M3) |
| Labelling | `FAKE`, `is_simulated=True` | `LIVE`, `is_simulated=False` |
| Production (`APP_ENV=production`) | Fails closed (`DEPENDENCY_UNAVAILABLE`) on fake verifier reports | Allowed when bound & complete |

## Note on Layering

`backend/app/orchestration/policies.py` currently imports `check_lesson_scope` from
`backend/app/adapters/memory/fake_memory_client.py` as a pure helper function. It has
no side effects and does not instantiate `FakeMemoryAdapter`; Members may leave it as-is
or move `check_lesson_scope` into `policies.py` during integration cleanup.
