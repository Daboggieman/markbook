"""Sync router — HTTP layer only (Phase 7, spec §11).

Every route declares `require(...)`/`authenticated()` (route-coverage guard).
The sync routes are self-service (a user works with their own devices and
their own assigned scope), so `authenticated()` gates them; the per-op
enforcement (device active, scores.enter scoped, editable state, template
validation, version check) lives in the service — the UI/client is a mirror,
never the referee.
"""
# ruff: noqa: B008  — Depends(...) in defaults is the FastAPI idiom.

import uuid

from fastapi import APIRouter, Depends, Header, Query

from app.access.dependency import authenticated, get_actor_db
from app.access.service import Actor
from app.platform.idempotency import require_idempotency_key
from app.platform.pagination import Page
from app.sync import schemas
from app.sync.service import SyncService

router = APIRouter(prefix="/sync", tags=["sync"])


@router.post("/devices/register", response_model=schemas.DeviceRegisterResponse, status_code=201)
async def register_device(
    body: schemas.DeviceRegisterRequest,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> schemas.DeviceRegisterResponse:
    """Register a device for offline work (spec §11.1 step 1). The per-device
    key comes back ONCE — this response is its only delivery."""
    service = SyncService(session)
    response = await service.register_device(actor=actor, label=body.label, platform=body.platform)
    await session.commit()
    return response


@router.get("/devices", response_model=Page[schemas.DeviceListItem])
async def list_devices(
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
    page_size: int | None = Query(default=None, ge=1, le=200),
    cursor: str | None = Query(default=None),
    before: str | None = Query(default=None),
) -> Page[schemas.DeviceListItem]:
    """The current user's registered devices (own only), oldest first."""
    from app.identity.service import IdentityService
    from app.platform.pagination import parse_cursor_pair, validate_page_size

    walk_cursor, backward = parse_cursor_pair(cursor, before)
    devices, total, returned, next_cursor, prev_cursor = await IdentityService(
        session
    ).list_devices(
        user_id=actor.user_id,
        school_id=actor.school_id,
        page_size=validate_page_size(page_size),
        cursor=walk_cursor,
        backward=backward,
    )
    return Page[schemas.DeviceListItem](
        items=[schemas.DeviceListItem.model_validate(d) for d in devices],
        total=total,
        page_size=returned,
        next_cursor=next_cursor,
        prev_cursor=prev_cursor,
    )


@router.post("/devices/{device_id}/revoke", response_model=dict[str, bool])
async def revoke_device(
    device_id: uuid.UUID,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> dict[str, bool]:
    """Revoke one of the user's own devices (spec §13.1). The device wipes
    its local data on its next contact."""
    from app.identity.service import IdentityService

    ok = await IdentityService(session).revoke_device(
        user_id=actor.user_id, school_id=actor.school_id, device_id=device_id
    )
    await session.commit()
    if not ok:
        from app.platform.errors import ProblemError

        raise ProblemError("NOT_FOUND", "Device not found", status=404)
    return {"revoked": True}


@router.post("/push", response_model=schemas.SyncPushResponse)
async def push(
    body: schemas.SyncPushRequest,
    x_device_id: uuid.UUID | None = Header(default=None),
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> schemas.SyncPushResponse:
    """An ordered op batch (spec §11.3). Each op settles in its own
    savepoint; per-op outcomes are durable and replay on retry."""
    service = SyncService(session)
    results = await service.push(actor=actor, device_id=x_device_id, ops=body.ops)
    await session.commit()
    return schemas.SyncPushResponse(results=results)


@router.get("/bootstrap", response_model=schemas.BootstrapResponse)
async def bootstrap(
    x_device_id: uuid.UUID | None = Header(default=None),
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> schemas.BootstrapResponse:
    """The minimum data for the user's scope (spec §11.1 step 2): assigned
    assessments in editable states, rosters, template definitions, scores."""
    service = SyncService(session)
    return await service.bootstrap(actor=actor, device_id=x_device_id)


@router.get("/pull", response_model=schemas.PullResponse)
async def pull(
    since: str = Query(default=""),
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> schemas.PullResponse:
    """Changed rows within scope since the (updated_at, id) cursor (§11.5)."""
    service = SyncService(session)
    return await service.pull(actor=actor, since=since)
