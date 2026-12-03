"""Sync repository — queries only, no HTTP, no business rules (Phase 7)."""

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assessment.models import Score
from app.sync.models import SyncOperation


class SyncRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get_by_idempotency_key(self, idempotency_key: uuid.UUID) -> SyncOperation | None:
        """The dedupe lookup (§11.3 step 1): a re-pushed op replays this row."""
        result = await self._s.execute(
            select(SyncOperation).where(SyncOperation.idempotency_key == idempotency_key)
        )
        return result.scalar_one_or_none()

    async def add(self, op: SyncOperation) -> SyncOperation:
        self._s.add(op)
        await self._s.flush()
        return op

    # ---- pull (§11.5) -------------------------------------------------------

    async def scores_changed_since_cursor(
        self,
        school_id: uuid.UUID,
        since_updated_at: datetime,
        since_id: uuid.UUID,
        *,
        assessment_ids: list[uuid.UUID],
        limit: int = 500,
    ) -> list[Score]:
        """Changed rows within scope, strictly after the (updated_at, id)
        cursor, cursor-ordered — the §11.5 pull contract."""
        if not assessment_ids:
            return []
        from sqlalchemy import tuple_

        result = await self._s.execute(
            select(Score)
            .where(
                Score.school_id == school_id,
                Score.assessment_id.in_(assessment_ids),
                tuple_(Score.updated_at, Score.id) > (since_updated_at, since_id),
            )
            .order_by(Score.updated_at, Score.id)
            .limit(limit)
        )
        return list(result.scalars().all())
