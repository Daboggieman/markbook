"""Audit read surface — the paged event-log review endpoint (spec §6.6).

The tamper-evident log is written only through `AuditService.write`; this
router is its review side, gated by the audit_logs.view permission like the
rest of the audit catalogue. Newest first, keyset-paginated (`cursor` /
`before`). The audit_logs.view grant is the review role; actual verification
of chain integrity is the nightly worker job, not this endpoint.
"""

# ruff: noqa: B008  — Depends(require(...)) in defaults is the FastAPI idiom.


from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.dependency import get_actor_db, require
from app.access.service import Actor
from app.audit import schemas
from app.audit.service import AuditService
from app.platform.pagination import Page, parse_cursor_pair, validate_page_size

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("/events", response_model=Page[schemas.AuditEventItem])
async def list_audit_events(
    actor: Actor = Depends(require("audit_logs.view")),
    session: AsyncSession = Depends(get_actor_db),
    page_size: int | None = Query(default=None, ge=1, le=200),
    cursor: str | None = Query(default=None),
    before: str | None = Query(default=None),
) -> Page[schemas.AuditEventItem]:
    """Newest-first review of the school's event log (spec §6.6)."""
    walk_cursor, backward = parse_cursor_pair(cursor, before)
    service = AuditService(session, actor)
    items, total, returned, next_cursor, prev_cursor = await service.list_events(
        school_id=actor.school_id,
        page_size=validate_page_size(page_size),
        cursor=walk_cursor,
        backward=backward,
    )
    return Page[schemas.AuditEventItem](
        items=items,
        total=total,
        page_size=returned,
        next_cursor=next_cursor,
        prev_cursor=prev_cursor,
    )
