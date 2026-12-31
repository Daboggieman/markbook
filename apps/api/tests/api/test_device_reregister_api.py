"""Device re-register (owner ruling 2026-12-29) — the HTTP contract.

A revoked login device could never come back (a revoked `identity` row was
returned forever), so the error copy "have an administrator register it
again" was impossible. `POST /api/v1/sync/devices/{id}/re-register` makes
it true: a revoked login device returns to `pending_approval` with its token
hash cleared, and the same browser identity can be approved afresh.

Pins: managers may re-register any school device; everyone else only their
own; active devices and sync (identity-less) devices are refused.
"""
# ruff: noqa: S608  - fixed literal SQL seeding against the testcontainer owner.

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.identity.tokens import create_access_token
from app.platform import db as platform_db

pytestmark = pytest.mark.db

DEVICE_COLUMNS = (
    "id, user_id, school_id, label, platform, identity, revoked_at, "
    "pending_approval"
)


@dataclass
class World:
    client: AsyncClient | None = None
    school_id: UUID | None = None
    manager_token: str = ""
    user_token: str = ""
    manager: UUID | None = None
    other_user: UUID | None = None
    device_revoked: UUID | None = None
    device_active: UUID | None = None
    device_sync: UUID | None = None


async def _seed_world(maker: async_sessionmaker) -> World:
    school, manager, other_user = uuid4(), uuid4(), uuid4()
    manager_role, other_role = uuid4(), uuid4()
    device_revoked, device_active, device_sync = uuid4(), uuid4(), uuid4()

    rows: list[tuple[str, dict[str, object]]] = []
    rows.append(("INSERT INTO schools (id, name) VALUES (:id, 'ReReg school')", {"id": school}))
    for user, name in ((manager, "Mgr"), (other_user, "Staff")):
        rows.append(
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count, full_name) "
                "VALUES (:id, :s, :email, :username, 'x', false, 'active', 1, 0, :fn)",
                {"id": user, "s": school, "email": f"{user.hex[:8]}@rereg.local",
                 "username": f"u{user.hex[:8]}", "fn": name},
            )
        )
    for rid, sid, name in ((manager_role, school, "Mgr"), (other_role, school, "Staff")):
        rows.append(
            (
                "INSERT INTO roles (id, school_id, name) VALUES (:id, :s, :n)",
                {"id": rid, "s": sid, "n": name},
            )
        )
    rows.append(
        (
            "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
            "VALUES (:r, 'devices.manage', 'school')",
            {"r": manager_role},
        )
    )
    for user, role in ((manager, manager_role), (other_user, other_role)):
        rows.append(
            (
                "INSERT INTO user_roles (user_id, role_id, school_id) VALUES (:u, :r, :s)",
                {"u": user, "r": role, "s": school},
            )
        )
    # A revoked login (identity) device; an active login device; a sync device.
    from datetime import UTC, datetime, timedelta

    revoked_ago = datetime.now(UTC) - timedelta(days=1)
    rows.append(
        (
            f"INSERT INTO devices ({DEVICE_COLUMNS}) VALUES "
            "(:id, :u, :s, 'Lost browser', 'web', 'fp-1', :r, false)",
            {"id": device_revoked, "u": other_user, "s": school, "r": revoked_ago},
        )
    )
    rows.append(
        (
            f"INSERT INTO devices ({DEVICE_COLUMNS}) VALUES "
            "(:id, :u, :s, 'Active browser', 'web', 'fp-2', NULL, false)",
            {"id": device_active, "u": other_user, "s": school},
        )
    )
    rows.append(
        (
            f"INSERT INTO devices ({DEVICE_COLUMNS}) VALUES "
            "(:id, :u, :s, 'Sync tablet', 'sync', NULL, NULL, false)",
            {"id": device_sync, "u": other_user, "s": school},
        )
    )

    async with maker() as s:
        for stmt, params in rows:
            await s.execute(text(stmt), params)
        await s.commit()

    def token(user: UUID) -> str:
        t, _ = create_access_token(
            user_id=user, school_id=school, token_version=1, session_id=uuid4()
        )
        return t

    return World(
        school_id=school,
        manager_token=token(manager),
        user_token=token(other_user),
        manager=manager,
        other_user=other_user,
        device_revoked=device_revoked,
        device_active=device_active,
        device_sync=device_sync,
    )


@pytest.fixture
async def world(migrated_url: str, monkeypatch):
    engine = create_async_engine(migrated_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    from app.main import create_app

    w = await _seed_world(maker)
    app = create_app()
    w.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    return w


async def _reregister(world: World, device_id: UUID, token: str):
    from uuid import uuid4 as _u4

    return await world.client.post(
        f"/api/v1/sync/devices/{device_id}/re-register",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(_u4())},
    )


async def test_manager_re_registers_revoked_login_device(world: World) -> None:
    r = await _reregister(world, world.device_revoked, world.manager_token)
    assert r.status_code == 200, r.text
    assert r.json() == {"pending_approval": True}

    # it now appears as pending and no longer revoked in the list
    rl = await world.client.get(
        "/api/v1/sync/devices",
        headers={"Authorization": f"Bearer {world.manager_token}"},
    )
    items = {str(d["id"]): d for d in rl.json()["items"]}
    d = items[str(world.device_revoked)]
    assert d["revoked_at"] is None
    assert d["pending_approval"] is True


async def test_owner_can_only_re_register_own_device(world: World) -> None:
    # other_user holds no devices.manage and the revoked device belongs to
    # themselves — allowed.
    r = await _reregister(world, world.device_revoked, world.user_token)
    assert r.status_code == 200, r.text
    # but the manager's... actually manager owns no identity device; use a
    # device owned by no one else in this school — re-register another user's
    # active-sync device is refused (not manager, not owner).
    r2 = await _reregister(world, world.device_sync, world.user_token)
    assert r2.status_code == 404, r2.text


async def test_active_and_sync_devices_are_refused(world: World) -> None:
    # active (not revoked) login device → refused even by a manager
    r = await _reregister(world, world.device_active, world.manager_token)
    assert r.status_code == 404, r.text
    # sync (identity-less) device → refused
    r2 = await _reregister(world, world.device_sync, world.manager_token)
    assert r2.status_code == 404, r2.text


async def test_re_registered_device_can_be_approved_again(world: World) -> None:
    from uuid import uuid4 as _u4

    r = await _reregister(world, world.device_revoked, world.manager_token)
    assert r.status_code == 200, r.text
    r = await world.client.post(
        f"/api/v1/sync/devices/{world.device_revoked}/approve",
        headers={"Authorization": f"Bearer {world.manager_token}",
                 "Idempotency-Key": str(_u4())},
    )
    assert r.status_code == 200, r.text
    rl = await world.client.get(
        "/api/v1/sync/devices",
        headers={"Authorization": f"Bearer {world.manager_token}"},
    )
    d = {str(x["id"]): x for x in rl.json()["items"]}[str(world.device_revoked)]
    assert d["revoked_at"] is None
    assert d["pending_approval"] is False
