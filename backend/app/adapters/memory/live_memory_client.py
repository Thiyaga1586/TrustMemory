"""Connect orchestration to the same persistent services used by the memory API."""

from backend.app.contracts.enums import ProviderMode
from backend.app.contracts.experiences import ExperienceRecord
from backend.app.contracts.lessons import LessonDraft, LessonRecord
from backend.app.contracts.retrieval import (
    ExperienceReceipt,
    OutcomeFeedback,
    OutcomeReceipt,
    RetrievalQuery,
    RetrievalResponse,
    StarterPack,
)
from backend.app.contracts.tasks import TaskContext
from backend.app.contracts.verification import VerificationReport
from backend.app.memory.api.services import MemoryServices
from backend.app.ports.base import DependencyDescriptor


class LiveMemoryAdapter:
    def __init__(self, services: MemoryServices):
        self.services = services

    def retrieve_lessons(self, query: RetrievalQuery) -> RetrievalResponse:
        return self.services.retrieval.retrieve_lessons(query)

    def build_starter_pack(self, agent_id: str, task: TaskContext) -> StarterPack:
        return self.services.retrieval.build_starter_pack(agent_id, task)

    def record_experience(self, experience: ExperienceRecord) -> ExperienceReceipt:
        saved = self.services.episodes.save_episode(experience)
        return ExperienceReceipt(
            receipt_id=f"exp_receipt_{experience.experience_id}"[:128],
            experience_id=experience.experience_id,
            recorded=True,
            recorded_at=saved.recorded_at,
        )

    def publish_candidate(self, draft: LessonDraft, idempotency_key: str) -> LessonRecord:
        return self.services.lessons.publish_candidate(draft, idempotency_key).record

    def get_lesson(self, lesson_id: str, version: int | None = None) -> LessonRecord:
        return self.services.lessons.get_lesson(lesson_id, version)

    def apply_verification_report(self, report: VerificationReport) -> LessonRecord:
        return self.services.lifecycle.apply_verification_report(report)

    def record_outcome(self, feedback: OutcomeFeedback) -> OutcomeReceipt:
        return self.services.outcomes.record_outcome(feedback)

    def describe(self) -> DependencyDescriptor:
        return DependencyDescriptor(
            dependency="memory",
            implementation="LiveMemoryAdapter",
            mode=ProviderMode.LIVE,
            is_simulated=False,
            notes="Persistent SQLite collective and private memory.",
        )
