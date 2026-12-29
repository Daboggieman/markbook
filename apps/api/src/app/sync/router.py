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

from app.access.dependency import authenticated, get_actor_db, load_grants, require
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
    """Register a device for offline work (spec §11.1 step 1). A fresh
    per-device key is returned for the client to keep (shown once, never
    retrievable again) — today it is informational only: sync requests
    authenticate with the JWT plus `x-device-id` (server-confirmed active +
    owned). The key is retained for future offline re-authentication."""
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
    """Registered devices, oldest first. A `devices.manage` holder sees every
    device in the school (including pending login requests to approve);
    everyone else sees their own."""
    from app.identity.service import IdentityService
    from app.platform.pagination import parse_cursor_pair, validate_page_size

    grants = await load_grants(session, actor.user_id)
    is_manager = any(code == "devices.manage" for code, _scope in grants)
    walk_cursor, backward = parse_cursor_pair(cursor, before)
    devices, total, returned, next_cursor, prev_cursor = await IdentityService(
        session
    ).list_devices(
        user_id=None if is_manager else actor.user_id,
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
    """Revoke a device (spec §13.1). The device wipes its local data on its
    next contact. A `devices.manage` holder may revoke any school device;
    everyone else only their own."""
    from app.identity.service import IdentityService

    grants = await load_grants(session, actor.user_id)
    ok = await IdentityService(session).revoke_device(
        user_id=actor.user_id,
        school_id=actor.school_id,
        device_id=device_id,
        is_manager=any(code == "devices.manage" for code, _scope in grants),
    )
    await session.commit()
    if not ok:
        from app.platform.errors import ProblemError

        raise ProblemError("NOT_FOUND", "Device not found", status=404)
    return {"revoked": True}


@router.post("/devices/{device_id}/approve", response_model=dict[str, bool], status_code=200)
async def approve_device(
    device_id: uuid.UUID,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("devices.manage")),
    session=Depends(get_actor_db),
) -> dict[str, bool]:
    """Approve a pending login device (round-1 D1). The browser may then sign
    in. Nothing is changed when the device is already approved or revoked."""
    from app.identity.service import IdentityService

    ok = await IdentityService(session).approve_device(
        school_id=actor.school_id, device_id=device_id
    )
    await session.commit()
    if not ok:
        from app.platform.errors import ProblemError

        raise ProblemError("NOT_FOUND", "No pending device to approve", status=404)
    return {"approved": True}


@router.post("/devices/{device_id}/re-register", response_model=dict[str, bool])
async def reregister_device(
    device_id: uuid.UUID,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> dict[str, bool]:
    """Put a revoked login device back into the pending-approval queue (owner
    ruling 2026-12-29): same browser identity can be approved and re-tokenise
    instead of being locked out forever. A `devices.manage` holder may
    re-register any school device; everyone else only their own."""
    from app.identity.service import IdentityService

    grants = await load_grants(session, actor.user_id)
    ok = await IdentityService(session).reregister_device(
        user_id=actor.user_id,
        school_id=actor.school_id,
        device_id=device_id,
        is_manager=any(code == "devices.manage" for code, _scope in grants),
    )
    await session.commit()
    if not ok:
        from app.platform.errors import ProblemError

        raise ProblemError("NOT_FOUND", "No revoked device to re-register", status=404)
    return {"pending_approval": True}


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
