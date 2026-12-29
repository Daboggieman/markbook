"""Dashboard service — one permission-aware school summary (Phase 8).

Component visibility mirrors the old client page's independent degrade, but
computed here against the actor's real grants:

- students.view        → students + guardians totals
- academic.view        → current session, classes, subjects
- assessments.view     → assessments total
- review-pipeline      → pending_reviews (any code that can act on or see it)
- queue permissions    → things_to_review (the queues the actor may act on)
- audit_logs.view      → recent activity feed

Missing permission → `None` on the wire; the client renders what it gets.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.academic.schemas import AcademicSessionResponse
from app.access.dependency import load_grants
from app.access.service import Actor
from app.dashboard.repository import DashboardRepository
from app.dashboard.schemas import (
    ActivityItem,
    DashboardSummary,
    PendingReviews,
    ReviewQueue,
)

#: Codes that see (or act on) the review pipeline and expect the pending panel.
PIPELINE_CODES = frozenset(
    {"scores.review", "results.approve", "results.lock", "results.publish", "assessments.view"}
)


@dataclass(frozen=True)
class _QueueSpec:
    """One things-to-review entry: permission, state filter, copy."""

    key: str
    label: str
    permission: str
    states: tuple[str, ...]


_QUEUE_SPECS: tuple[_QueueSpec, ...] = (
    _QueueSpec("review", "Assessments ready to start review", "scores.review", ("submitted",)),
    _QueueSpec("approve", "Assessments ready to approve", "results.approve", ("under_review",)),
    _QueueSpec("lock", "Results ready to lock", "results.lock", ("approved",)),
    _QueueSpec("publish", "Results ready to publish", "results.publish", ("locked",)),
)


def _activity_label(action: str) -> str:
    """Humanise a raw audit action for the feed (whitelist → fallback)."""
    labels = {
        "workflow.submit": "Submitted scores for review",
        "workflow.start_review": "Opened review on scores",
        "workflow.return": "Returned scores for rework",
        "workflow.approve": "Approved results",
        "workflow.lock": "Locked results",
        "workflow.publish": "Published results",
        "workflow.correct": "Issued a result correction",
        "documents.report_cards_requested": "Requested report cards",
        "documents.report_cards_generated": "Generated report cards",
        "documents.transcript_requested": "Requested a transcript",
        "documents.transcript_generated": "Generated a transcript",
        "documents.downloaded": "Downloaded a document",
        "grading.scheme.created": "Created a grading scheme",
        "grading.scheme.activated": "Activated a grading scheme",
        "results.process_requested": "Triggered result processing",
        "results.processed": "Processed results",
    }
    return labels.get(action, action.replace("_", " ").replace(".", " "))


class DashboardService:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session
        self._repo = DashboardRepository(session)

    async def summary(self, actor: Actor) -> DashboardSummary:
        grants = await load_grants(self._s, actor.user_id)
        codes = {code for code, _scope in grants}

        def has(code: str) -> bool:
            return code in codes

        out = DashboardSummary()

        if has("students.view"):
            out.students_total = await self._repo.count_students(actor.school_id)
            out.guardians_total = await self._repo.count_guardians(actor.school_id)

        if has("academic.view"):
            session_ = await self._repo.current_session(actor.school_id)
            out.current_session = (
                AcademicSessionResponse.model_validate(session_) if session_ else None
            )
            out.classes_total = await self._repo.count_classes(actor.school_id)
            out.subjects_total = await self._repo.count_subjects(actor.school_id)

        if has("assessments.view"):
            out.assessments_total = await self._repo.count_assessments(actor.school_id)

        if PIPELINE_CODES & codes:
            by_state = await self._repo.count_assessments_by_state(
                actor.school_id, ("submitted", "under_review")
            )
            out.pending_reviews = PendingReviews(
                submitted=by_state.get("submitted", 0),
                under_review=by_state.get("under_review", 0),
            )

        queues: list[ReviewQueue] = []
        for spec in _QUEUE_SPECS:
            if not has(spec.permission):
                continue
            by_state = await self._repo.count_assessments_by_state(
                actor.school_id, spec.states
            )
            queues.append(
                ReviewQueue(
                    key=spec.key,
                    label=spec.label,
                    href="/assessments",
                    workflow_state=spec.states[0],
                    count=sum(by_state.values()),
                )
            )
        if has("devices.manage"):
            queues.append(
                ReviewQueue(
                    key="devices",
                    label="Devices awaiting approval",
                    href="/devices",
                    workflow_state=None,
                    count=await self._repo.count_pending_devices(actor.school_id),
                )
            )
        queues.sort(key=lambda q: q.count, reverse=True)
        out.things_to_review = queues

        if has("audit_logs.view"):
            events = await self._repo.recent_activity(actor.school_id)
            out.recent_activity = [
                ActivityItem(
                    at=e["at"],
                    action=str(e["action"]),
                    label=_activity_label(str(e["action"])),
                    actor_name=(str(e["full_name"]) if e["full_name"] is not None else None),
                    entity_type=(str(e["entity_type"]) if e["entity_type"] is not None else None),
                )
                for e in events
            ]

        return out
