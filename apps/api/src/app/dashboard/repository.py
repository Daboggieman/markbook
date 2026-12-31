"""Dashboard reads — school-scoped SQL.

RLS tenant context is set by `get_actor_db` (the route dependency), and each
query also carries its own `school_id` filter, consistent with the other
repositories. No writes here.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import text as sa_text
from sqlalchemy.ext.asyncio import AsyncSession

from app.academic.models import AcademicSession


class DashboardRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def _scalar(self, sql: str, school_id: UUID, **extra: str) -> int:
        row = await self._s.execute(sa_text(sql), {"sid": school_id, **extra})
        return int(row.scalar() or 0)

    async def count_students(self, school_id: UUID) -> int:
        return await self._scalar(
            "SELECT count(*) FROM students WHERE school_id = :sid", school_id
        )

    async def count_guardians(self, school_id: UUID) -> int:
        return await self._scalar(
            "SELECT count(*) FROM guardians WHERE school_id = :sid", school_id
        )

    async def count_classes(self, school_id: UUID) -> int:
        return await self._scalar(
            "SELECT count(*) FROM classes WHERE school_id = :sid", school_id
        )

    async def count_subjects(self, school_id: UUID) -> int:
        return await self._scalar(
            "SELECT count(*) FROM subjects WHERE school_id = :sid", school_id
        )

    async def count_assessments(self, school_id: UUID) -> int:
        return await self._scalar(
            "SELECT count(*) FROM assessments WHERE school_id = :sid", school_id
        )

    async def count_pending_devices(self, school_id: UUID) -> int:
        return await self._scalar(
            "SELECT count(*) FROM devices WHERE school_id = :sid AND pending_approval",
            school_id,
        )

    async def count_assessments_by_state(
        self, school_id: UUID, states: tuple[str, ...]
    ) -> dict[str, int]:
        """Count assessments per workflow_state (only the requested states)."""
        if not states:
            return {}
        from sqlalchemy import func, select

        from app.assessment.models import Assessment

        result = await self._s.execute(
            select(Assessment.workflow_state, func.count())
            .where(
                Assessment.school_id == school_id,
                Assessment.workflow_state.in_(states),
            )
            .group_by(Assessment.workflow_state)
        )
        return {row[0]: int(row[1]) for row in result}

    async def current_session(self, school_id: UUID) -> AcademicSession | None:
        from sqlalchemy import select

        result = await self._s.execute(
            select(AcademicSession)
            .where(AcademicSession.school_id == school_id, AcademicSession.is_current)
            .order_by(AcademicSession.created_at.desc(), AcademicSession.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def recent_activity(
        self, school_id: UUID, *, limit: int = 10
    ) -> list[dict[str, object]]:
        """The newest audit events for the school, with the actor's name.

        Audit records carry the actor's id but not their display name, so the
        feed joins users for `full_name` (NULL for system events).
        """
        result = await self._s.execute(
            sa_text(
                "SELECT e.at, e.action, e.entity_type, e.entity_id, u.full_name "
                "FROM audit_events e "
                "LEFT JOIN users u ON u.id = e.actor_id AND u.school_id = e.school_id "
                "WHERE e.school_id = :sid "
                "ORDER BY e.at DESC, e.id DESC LIMIT :lim"
            ),
            {"sid": school_id, "lim": limit},
        )
        return [dict(row._mapping) for row in result]
