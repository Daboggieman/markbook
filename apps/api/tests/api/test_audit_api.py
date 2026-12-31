"""Audit events API tests (spec §6.6) — the new `GET /api/v1/audit/events`.

Pin the read contract: newest-first, keyset-paginated, tenant-scoped to the
actor's school, gated by audit_logs.view. Events are written through
AuditService.write (so the hash chain is real), then reviewed over HTTP.
"""
# ruff: noqa: S608  - fixed literal SQL seeding against the testcontainer owner.

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.access.service import Actor
from app.audit.service import AuditService
from app.identity.tokens import create_access_token
from app.platform import db as platform_db

pytestmark = pytest.mark.db


@dataclass
class World:
    maker: async_sessionmaker
    client: AsyncClient | None = None
    school_id: UUID | None = None
    other_school_id: UUID | None = None
    auditor_token: str = ""
    outsider_token: str = ""


async def _seed_world(maker: async_sessionmaker) -> World:
    school, other_school = uuid4(), uuid4()
    auditor, outsider = uuid4(), uuid4()
    auditor_role, outsider_role = uuid4(), uuid4()

    rows: list[tuple[str, dict[str, object]]] = []
    for sid, name in ((school, "Audit school"), (other_school, "Other school")):
        rows.append(("INSERT INTO schools (id, name) VALUES (:id, :n)", {"id": sid, "n": name}))
    for user, sid in ((auditor, school), (outsider, school)):
        rows.append(
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :s, :email, :username, 'x', false, 'active', 1, 0)",
                {
                    "id": user,
                    "s": sid,
                    "email": f"{user.hex[:8]}@audit.local",
                    "username": f"u{user.hex[:8]}",
                },
            )
        )
    for rid, sid, name in (
        (auditor_role, school, "Auditor"),
        (outsider_role, school, "Outsider"),
    ):
        rows.append(
            (
                "INSERT INTO roles (id, school_id, name) VALUES (:id, :s, :n)",
                {"id": rid, "s": sid, "n": name},
            )
        )
    rows.append(
        (
            "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
            "VALUES (:r, 'audit_logs.view', 'school')",
            {"r": auditor_role},
        )
    )
    rows.append(
        (
            "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
            "VALUES (:r, 'students.view', 'school')",
            {"r": outsider_role},
        )
    )
    for user, role in ((auditor, auditor_role), (outsider, outsider_role)):
        rows.append(
            (
                "INSERT INTO user_roles (user_id, role_id, school_id) VALUES (:u, :r, :s)",
                {"u": user, "r": role, "s": school},
            )
        )

    async with maker() as s:
        for stmt, params in rows:
            await s.execute(text(stmt), params)
        await s.commit()

    # Real hash-chained events via the service (audit_events.hash is NOT NULL).
    async with maker() as s:
        actor = Actor(
            user_id=auditor, school_id=school, token_version=1, session_id=uuid4()
        )
        svc = AuditService(s, actor)
        for action in ("student.created", "student.updated", "devices.approved"):
            await svc.write(action, entity_type="student", reason="seed")
        await s.commit()
        other_actor = Actor(
            user_id=auditor, school_id=other_school, token_version=1, session_id=uuid4()
        )
        await AuditService(s, other_actor).write("student.created", reason="other school")
        await s.commit()

    def token(user: UUID) -> str:
        t, _ = create_access_token(
            user_id=user, school_id=school, token_version=1, session_id=uuid4()
        )
        return t

    return World(
        maker=maker,
        school_id=school,
        other_school_id=other_school,
        auditor_token=token(auditor),
        outsider_token=token(outsider),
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


async def test_auditor_lists_newest_first_paged(world: World) -> None:
    headers = {"Authorization": f"Bearer {world.auditor_token}"}
    r = await world.client.get(
        "/api/v1/audit/events?page_size=2", headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 3  # the three seeded school events, not the other school's
    assert body["page_size"] == 2
    actions = [item["action"] for item in body["items"]]
    assert actions == ["devices.approved", "student.updated"]  # newest first
    assert body["next_cursor"] is not None

    r2 = await world.client.get(
        f"/api/v1/audit/events?page_size=2&cursor={body['next_cursor']}", headers=headers
    )
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert [item["action"] for item in body2["items"]] == ["student.created"]
    assert body2["total"] == 3


async def test_events_are_scoped_to_the_actor_school(world: World) -> None:
    headers = {"Authorization": f"Bearer {world.auditor_token}"}
    r = await world.client.get("/api/v1/audit/events", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 3
    for item in body["items"]:
        assert item["entity_type"] == "student"
        assert item["reason"] == "seed"
    # the other school's event never leaks in
    assert all("other school" not in (i.get("reason") or "") for i in body["items"])


async def test_without_audit_logs_view_is_forbidden(world: World) -> None:
    headers = {"Authorization": f"Bearer {world.outsider_token}"}
    r = await world.client.get("/api/v1/audit/events", headers=headers)
    assert r.status_code == 403, r.text


async def test_requires_a_bearer(world: World) -> None:
    r = await world.client.get("/api/v1/audit/events")
    assert r.status_code == 401, r.text
