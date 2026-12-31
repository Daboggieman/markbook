"""Dashboard schemas — a school-wide summary, grouped by permission.

Every field that depends on a permission the actor lacks is `None`/empty on
the wire, exactly like the old client-side degrade pattern, but decided on
the server where the actor's grants are known (Phase 8, owner brief 2026-12-27
"populate the dashboard").
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from app.academic.schemas import AcademicSessionResponse


class ReviewQueue(BaseModel):
    """One "things to review" queue the actor may act on."""

    key: str  # stable id, e.g. "review", "approve", "devices"
    label: str  # human sentence, e.g. "Assessments ready to start review"
    href: str  # where the actor goes to work the queue
    workflow_state: str | None = None  # assessment filter for /assessments
    count: int


class PendingReviews(BaseModel):
    """The review pipeline: awaiting start-review and awaiting approval."""

    submitted: int
    under_review: int


class ActivityItem(BaseModel):
    """One recent audit event, humanised for the dashboard feed."""

    at: datetime
    action: str  # raw audit action, e.g. "workflow.approve"
    label: str  # e.g. "Approved results"
    actor_name: str | None
    entity_type: str | None


class DashboardSummary(BaseModel):
    current_session: AcademicSessionResponse | None = None
    students_total: int | None = None
    guardians_total: int | None = None
    classes_total: int | None = None
    subjects_total: int | None = None
    assessments_total: int | None = None
    pending_reviews: PendingReviews | None = None
    things_to_review: list[ReviewQueue] = []
    recent_activity: list[ActivityItem] | None = None
