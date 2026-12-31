"""Identity API tests (Phase 8 reverify, 2026-12-18) - direct HTTP for the
admin-side identity router.

The auth flow (login/refresh/reauth/step-up) is pinned by the workflow API
tests, the refresh-reuse unit tests and the access-gates tests. What was
never exercised over HTTP is the admin user surface and MFA setup: user
listing, user creation (incl. the super-admin gate), status changes (incl.
the last-active-Super-Admin refusal), MFA secret setup + TOTP verify, and
logout. These pin that surface end to end.
"""
# ruff: noqa: S608  - fixed literal SQL seeding against the testcontainer owner.

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.identity.service import hash_password
from app.identity.tokens import create_access_token
from app.platform import db as platform_db

pytestmark = pytest.mark.db

PASSWORD = "correct-horse-battery-staple"

USER_PERMS = ("users.view", "users.create", "users.edit")


@dataclass
class World:
    maker: async_sessionmaker
    client: AsyncClient | None = None
    school_id: UUID | None = None
    admin_token: str = ""
    admin_id: UUID | None = None
    sa_id: UUID | None = None
    teacher_id: UUID | None = None

    def auth(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())}


async def _seed_world(maker: async_sessionmaker) -> World:
    rows: list[tuple[str, dict[str, object]]] = []

    school, admin, sa, teacher = uuid4(), uuid4(), uuid4(), uuid4()
    admin_role = uuid4()
    admin_session = uuid4()
    pw = hash_password(PASSWORD)

    rows.append(("INSERT INTO schools (id, name) VALUES (:id, 'Identity school')", {"id": school}))
    rows.extend(
        [
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :s, :email, :username, :pw, :sa, 'active', 1, 0)",
                {
                    "id": admin,
                    "s": school,
                    "email": "admin@id.local",
                    "username": "admin",
                    "pw": pw,
                    "sa": False,
                },
            ),
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :s, :email, :username, :pw, :sa, 'active', 1, 0)",
                {
                    "id": sa,
                    "s": school,
                    "email": "sa@id.local",
                    "username": "superadmin",
                    "pw": pw,
                    "sa": True,
                },
            ),
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :s, :email, :username, :pw, :sa, 'active', 1, 0)",
                {
                    "id": teacher,
                    "s": school,
                    "email": "teacher@id.local",
                    "username": "teacher",
                    "pw": pw,
                    "sa": False,
                },
            ),
        ]
    )
    rows.append(
        (
            "INSERT INTO roles (id, school_id, name) VALUES (:id, :s, 'Admin')",
            {"id": admin_role, "s": school},
        )
    )
    for code in USER_PERMS:
        rows.append(
            (
                "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
                "VALUES (:r, :p, 'school')",
                {"r": admin_role, "p": code},
            )
        )
    rows.extend(
        [
            (
                "INSERT INTO user_roles (user_id, role_id, school_id) VALUES (:u, :r, :s)",
                {"u": admin, "r": admin_role, "s": school},
            ),
            (
                "INSERT INTO sessions (id, school_id, user_id, refresh_token_hash, expires_at) "
                "VALUES (:id, :s, :u, '\\x00', NOW() + INTERVAL '30 days')",
                {"id": admin_session, "s": school, "u": admin},
            ),
        ]
    )

    async with maker() as s:
        for stmt, params in rows:
            await s.execute(text(stmt), params)
        await s.commit()

    admin_token, _ = create_access_token(
        user_id=admin, school_id=school, token_version=1, session_id=admin_session
    )
    return World(
        maker=maker,
        school_id=school,
        admin_token=admin_token,
        admin_id=admin,
        sa_id=sa,
        teacher_id=teacher,
    )


@pytest.fixture
async def world(migrated_url: str, monkeypatch):
    """App wired at the testcontainer DB + one fully seeded school."""
    engine = create_async_engine(migrated_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    from app.main import create_app

    w = await _seed_world(maker)
    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        w.client = client
        yield w
    await engine.dispose()


class TestUsersSurface:
    async def test_profile_and_list(self, world) -> None:
        me = await world.client.get("/api/v1/auth/users/me", headers=world.auth(world.admin_token))
        assert me.status_code == 200
        body = me.json()
        assert body["user_id"] == str(world.admin_id)
        assert "users.view" in [p["code"] for p in body["effective_permissions"]]

        listed = await world.client.get("/api/v1/auth/users", headers=world.auth(world.admin_token))
        assert listed.status_code == 200
        emails = [u["email"] for u in listed.json()["items"]]
        assert emails == ["admin@id.local", "sa@id.local", "teacher@id.local"]

    async def test_create_user_and_duplicate_email_conflict(self, world) -> None:
        r = await world.client.post(
            "/api/v1/auth/users",
            json={"email": "new@example.com", "username": "newuser", "password": PASSWORD},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        assert r.json()["email"] == "new@example.com"

        dup = await world.client.post(
            "/api/v1/auth/users",
            json={"email": "new@example.com", "username": "other", "password": PASSWORD},
            headers=world.auth(world.admin_token),
        )
        assert dup.status_code == 409
        assert dup.json()["code"] == "CONFLICT"

    async def test_create_super_admin_requires_roles_manage(self, world) -> None:
        r = await world.client.post(
            "/api/v1/auth/users",
            json={
                "email": "ninja@example.com",
                "username": "ninja",
                "password": PASSWORD,
                "is_super_admin": True,
            },
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 403
        assert r.json()["code"] == "PERMISSION_DENIED"

    async def test_suspend_teacher_and_deactivate_last_sa_conflicts(self, world) -> None:
        suspended = await world.client.patch(
            f"/api/v1/auth/users/{world.teacher_id}",
            json={"status": "suspended"},
            headers=world.auth(world.admin_token),
        )
        assert suspended.status_code == 200
        assert suspended.json()["status"] == "suspended"

        deact = await world.client.patch(
            f"/api/v1/auth/users/{world.sa_id}",
            json={"status": "deactivated"},
            headers=world.auth(world.admin_token),
        )
        assert deact.status_code == 409
        assert deact.json()["code"] == "CONFLICT"

    async def test_mfa_setup_and_verify_roundtrip(self, world) -> None:
        import pyotp

        setup = await world.client.get(
            "/api/v1/auth/users/me/mfa/setup", headers=world.auth(world.admin_token)
        )
        assert setup.status_code == 200
        secret = setup.json()["secret"]
        assert setup.json()["otpauth_uri"].startswith("otpauth://")

        code = pyotp.TOTP(secret).now()
        good = await world.client.post(
            "/api/v1/auth/users/me/mfa/verify",
            json={"totp_code": code},
            headers=world.auth(world.admin_token),
        )
        assert good.status_code == 200
        assert good.json() == {"verified": True}

        bad = await world.client.post(
            "/api/v1/auth/users/me/mfa/verify",
            json={"totp_code": "000000"},
            headers=world.auth(world.admin_token),
        )
        assert bad.json() == {"verified": False}

    async def test_logout_revokes_session(self, world) -> None:
        r = await world.client.post("/api/v1/auth/logout", headers=world.auth(world.admin_token))
        assert r.status_code == 200
        assert r.json() == {"status": "logged_out"}

        async with world.maker() as s:
            revoked = (
                await s.execute(
                    text("SELECT revoked_at IS NOT NULL FROM sessions WHERE id = :i"),
                    {"i": _session_id(world.admin_token)},
                )
            ).scalar()
        assert revoked is True

    async def test_teacher_without_user_perms_gets_403(self, world) -> None:
        from app.identity.tokens import create_access_token as mint

        teacher_token, _ = mint(
            user_id=world.teacher_id,
            school_id=world.school_id,
            token_version=1,
            session_id=uuid4(),
        )
        r = await world.client.get("/api/v1/auth/users", headers=world.auth(teacher_token))
        assert r.status_code == 403
        assert r.json()["code"] == "PERMISSION_DENIED"


def _session_id(token: str) -> UUID:
    from app.identity.tokens import decode_access_token

    return UUID(decode_access_token(token)["session_id"])
