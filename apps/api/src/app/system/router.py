"""Universal system API (Phase 8, owner brief 2026-12-29): the governing realm
for every school using markbook.

The operator (an `is_super_admin` user) manages the realm from their own
school account: reads the alert box the nightly audit job writes into, posts
notifications/update alerts, registers schools, approves a school's FIRST
device, and reads per-school footing. All routes are gated by
`require_system_admin` — the application-layer cross-tenant grant — and the
realm's own table (`system_alerts`) is tenant-free, so the operator sees
every school from one console.
"""

# ruff: noqa: B008  — Depends(require(...)) in defaults is the FastAPI idiom.

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.dependency import get_actor_db, require_system_admin
from app.access.service import Actor
from app.platform.db import set_tenant_context
from app.platform.errors import ProblemError
from app.platform.idempotency import require_idempotency_key
from app.platform.pagination import Page, parse_cursor_pair, validate_page_size
from app.system import schemas
from app.system.service import SystemService

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/alerts", response_model=Page[schemas.SystemAlertItem])
async def list_system_alerts(
    actor: Actor = Depends(require_system_admin()),
    session: AsyncSession = Depends(get_actor_db),
    page_size: int | None = Query(default=None, ge=1, le=200),
    cursor: str | None = Query(default=None),
    before: str | None = Query(default=None),
) -> Page[schemas.SystemAlertItem]:
    """Newest-first, keyset-paginated view of EVERY school's alerts (the alert
    box the audit-cron break writes into)."""
    walk_cursor, backward = parse_cursor_pair(cursor, before)
    service = SystemService(session)
    items, total, returned, next_cursor, prev_cursor = await service.list_alerts(
        page_size=validate_page_size(page_size),
        cursor=walk_cursor,
        backward=backward,
    )
    return Page[schemas.SystemAlertItem](
        items=items,
        total=total,
        page_size=returned,
        next_cursor=next_cursor,
        prev_cursor=prev_cursor,
    )


@router.post("/alerts", response_model=schemas.SystemAlertItem, status_code=201)
async def post_system_alert(
    body: schemas.NewSystemAlertIn,
    actor: Actor = Depends(require_system_admin()),
    session: AsyncSession = Depends(get_actor_db),
) -> schemas.SystemAlertItem:
    """Operator posts a notification / update alert (internal system comms).

    `school_id` may name the school it is about, or be omitted for a
    system-wide notice."""
    alert = await SystemService(session).record_alert(
        school_id=body.school_id,
        severity=body.severity,
        code=body.code,
        details=body.details,
    )
    await session.commit()
    return schemas.SystemAlertItem(
        id=alert.id,
        school_id=alert.school_id,
        at=alert.at,
        severity=alert.severity,
        code=alert.code,
        details=alert.details,
        seen=alert.seen,
    )


@router.get("/schools", response_model=list[schemas.SchoolRegistryItem])
async def list_school_registry(
    actor: Actor = Depends(require_system_admin()),
    session: AsyncSession = Depends(get_actor_db),
) -> list[schemas.SchoolRegistryItem]:
    """The registry: every school using markbook (tenant root has no RLS)."""
    return await SystemService(session).list_schools()


@router.post("/schools", response_model=schemas.SchoolRegistryItem, status_code=201)
async def register_school(
    body: schemas.NewSchoolIn,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require_system_admin()),
    session: AsyncSession = Depends(get_actor_db),
) -> schemas.SchoolRegistryItem:
    """Operator registers a new school before it starts using markbook."""
    school = await SystemService(session).create_school(name=body.name)
    await session.commit()
    return schemas.SchoolRegistryItem(id=school.id, name=school.name, created_at=school.created_at)


@router.get("/schools/{school_id}/footing", response_model=schemas.SchoolFootingOut)
async def school_footing(
    school_id: uuid.UUID,
    actor: Actor = Depends(require_system_admin()),
    session: AsyncSession = Depends(get_actor_db),
) -> schemas.SchoolFootingOut:
    """A registered school's footprint. `devices`/`users` are RLS tenant
    tables, so this transaction is re-scoped to the named school first."""
    await set_tenant_context(session, str(school_id))
    footing = await SystemService(session).school_footing(school_id)
    return schemas.SchoolFootingOut(**footing)


@router.post(
    "/schools/{school_id}/devices/{device_id}/approve-first",
    response_model=dict[str, bool],
)
async def approve_first_device(
    school_id: uuid.UUID,
    device_id: uuid.UUID,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require_system_admin()),
    session: AsyncSession = Depends(get_actor_db),
) -> dict[str, bool]:
    """Operator approves a school's FIRST login device (bootstrap gate).

    The school has no local device manager yet, so its bootstrap browser sits
    pending; this lets the governing operator let that one through. The write
    re-scopes the transaction to the named school (device RLS), and the
    service bounds by that school + pending — nothing else qualifies."""
    await set_tenant_context(session, str(school_id))
    ok = await SystemService(session).approve_first_device(
        school_id=school_id, device_id=device_id
    )
    await session.commit()
    if not ok:
        raise ProblemError(
            "NOT_FOUND",
            "No pending device to approve for that school",
            status=404,
        )
    return {"pending_approval": False}
