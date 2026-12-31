"""The roles platform endpoints (Phase 6).

Phase 1/2 built the storage seam and the schemas; the router exposing them is
new. These tests drive the five routes over real HTTP against the throwaway
Postgres: the happy-path lifecycle (catalogue → create role → attach grants →
grant to user → effective_permissions flow through → revoke) plus the gate
matrix (401 without a token, 403 without the permission, 422 unknown codes,
403 super-admin escalation).
"""

from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.identity.tokens import create_access_token

USER_SQL = (
    "INSERT INTO users (id, school_id, email, username, password_hash, "
    "is_super_admin, status, token_version, failed_login_count) "
    "VALUES (:id, :s, :email, :u, :pw, :sa, 'active', 1, 0)"
)
ROLE_SQL = "INSERT INTO roles (id, school_id, name, is_super_admin) VALUES (:i, :s, :n, :sa)"
GRANT_SQL = (
    "INSERT INTO role_permissions (role_id, permission_code, scope_type) VALUES (:r, :p, :sc)"
)
USER_ROLE_SQL = (
    "INSERT INTO user_roles (user_id, role_id, school_id, granted_by) VALUES (:u, :r, :s, NULL)"
)


async def _seed(url: str, stmts: list[tuple[str, dict]]) -> None:
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        for stmt, params in stmts:
            await conn.execute(text(stmt), params)
    await engine.dispose()


def _authed_app(monkeypatch, url: str):
    from app.main import create_app
    from app.platform import db as platform_db

    engine = create_async_engine(url)
    monkeypatch.setattr(
        platform_db, "_sessionmaker", async_sessionmaker(engine, expire_on_commit=False)
    )
    app = create_app()
    return app, engine


@pytest.mark.db
class TestRolesLifecycle:
    async def test_full_lifecycle(self, migrated_url: str, monkeypatch) -> None:
        """Catalogue → create role → attach grants → grant to a second user →
        the grants show up in that user's effective_permissions → revoke."""
        app, engine = _authed_app(monkeypatch, migrated_url)
        school, admin, user2, role = uuid4(), uuid4(), uuid4(), uuid4()
        await _seed(
            migrated_url,
            [
                (
                    "INSERT INTO schools (id, name) VALUES (:i, :n) ON CONFLICT (id) DO NOTHING",
                    {"i": school, "n": "RolesApi"},
                ),
                (
                    USER_SQL,
                    {
                        "id": admin,
                        "s": school,
                        "email": "admin@roles.local",
                        "u": "roles_admin",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (
                    USER_SQL,
                    {
                        "id": user2,
                        "s": school,
                        "email": "u2@roles.local",
                        "u": "roles_u2",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (ROLE_SQL, {"i": role, "s": school, "n": "Clerk", "sa": False}),
                (GRANT_SQL, {"r": role, "p": "roles.view", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "roles.manage", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "permissions.view", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "users.view", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "users.edit", "sc": "school"}),
                (USER_ROLE_SQL, {"u": admin, "r": role, "s": school}),
            ],
        )
        token, _ = create_access_token(
            user_id=admin, school_id=school, token_version=1, session_id=uuid4()
        )
        headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            # catalogue
            r = await c.get("/api/v1/permissions", headers=headers)
            assert r.status_code == 200, r.text
            assert "roles.manage" in [p["code"] for p in r.json()]

            # create with initial grants
            r = await c.post(
                "/api/v1/roles",
                headers=headers,
                json={
                    "name": "Form Master",
                    "description": "watches a form",
                    "permission_ids": [["students.view", "school"]],
                },
            )
            assert r.status_code == 201, r.text
            form_master = r.json()
            assert [p["code"] for p in form_master["permissions"]] == ["students.view"]

            # list includes it
            r = await c.get("/api/v1/roles", headers=headers)
            assert r.status_code == 200, r.text
            assert any(g["name"] == "Form Master" for g in r.json())

            # attach (code re-uses the upsert path, re-scoping students.view)
            r = await c.post(
                f"/api/v1/roles/{form_master['id']}/permissions",
                headers=headers,
                json={"permission_codes": ["students.view"], "scope_type": "assigned"},
            )
            assert r.status_code == 200, r.text
            assert r.json()["permissions"] == [{"code": "students.view", "scope_type": "assigned"}]

            # grant the role to user2 — their /me now carries the permission
            r = await c.post(
                f"/api/v1/users/{user2}/roles", headers=headers, json={"role_id": form_master["id"]}
            )
            assert r.status_code == 200, r.text
            # the new listing endpoint shows the held role
            r = await c.get(f"/api/v1/users/{user2}/roles", headers=headers)
            assert r.status_code == 200, r.text
            assert [g["name"] for g in r.json()] == ["Form Master"]
            token2, _ = create_access_token(
                user_id=user2, school_id=school, token_version=1, session_id=uuid4()
            )
            r = await c.get("/api/v1/auth/users/me", headers={"Authorization": f"Bearer {token2}"})
            assert r.status_code == 200, r.text
            assert ("students.view", "assigned") in [
                (p["code"], p["scope_type"]) for p in r.json()["effective_permissions"]
            ]

            # revoke — the permission is gone again
            r = await c.delete(f"/api/v1/users/{user2}/roles/{form_master['id']}", headers=headers)
            assert r.status_code == 200, r.text
            assert r.json()["removed"] is True
            r = await c.get("/api/v1/auth/users/me", headers={"Authorization": f"Bearer {token2}"})
            assert r.json()["effective_permissions"] == []

            # validation: unknown permission code → 422, not an FK 500
            r = await c.post(
                "/api/v1/roles",
                headers=headers,
                json={"name": "Broken", "permission_ids": [["not_a_code", "school"]]},
            )
            assert r.status_code == 422, r.text

        await engine.dispose()

    async def test_gates(self, migrated_url: str, monkeypatch) -> None:
        """401 without a token; 403 without the permission; granting a
        super-admin role needs roles.manage beyond users.edit."""
        app, engine = _authed_app(monkeypatch, migrated_url)
        school, user, sa_role, edit_role = uuid4(), uuid4(), uuid4(), uuid4()
        await _seed(
            migrated_url,
            [
                (
                    "INSERT INTO schools (id, name) VALUES (:i, :n) ON CONFLICT (id) DO NOTHING",
                    {"i": school, "n": "RolesGate"},
                ),
                (
                    USER_SQL,
                    {
                        "id": user,
                        "s": school,
                        "email": "g@roles.local",
                        "u": "g_user",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (ROLE_SQL, {"i": sa_role, "s": school, "n": "Big Admin", "sa": True}),
            ],
        )
        await _seed(
            migrated_url,
            [
                (ROLE_SQL, {"i": edit_role, "s": school, "n": "Editor", "sa": False}),
                (GRANT_SQL, {"r": edit_role, "p": "users.edit", "sc": "school"}),
                (USER_ROLE_SQL, {"u": user, "r": edit_role, "s": school}),
            ],
        )
        token, _ = create_access_token(
            user_id=user, school_id=school, token_version=1, session_id=uuid4()
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.get("/api/v1/roles")
            assert r.status_code == 401, r.text

            r = await c.get("/api/v1/roles", headers={"Authorization": f"Bearer {token}"})
            assert r.status_code == 403, r.text

            # users.edit alone must NOT be able to grant a super-admin role
            r = await c.post(
                f"/api/v1/users/{user}/roles",
                headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())},
                json={"role_id": str(sa_role)},
            )
            assert r.status_code == 403, r.text
        await engine.dispose()


PRESET_ROLE_SQL = (
    "INSERT INTO roles (id, school_id, name, is_super_admin, is_preset, description) "
    "VALUES (:i, :s, :n, :sa, true, :d)"
)


class TestRoleReshaping:
    """U1 additions: rename, remove a permission, delete a role — plus the
    preset roles the migration seeds, which are protected from deletion."""

    async def test_payload_carries_is_preset(self, migrated_url: str, monkeypatch) -> None:
        """Every role response exposes is_preset so the UI can badge presets."""
        app, engine = _authed_app(monkeypatch, migrated_url)
        school, admin, role = uuid4(), uuid4(), uuid4()
        await _seed(
            migrated_url,
            [
                (
                    "INSERT INTO schools (id, name) VALUES (:i, :n) ON CONFLICT (id) DO NOTHING",
                    {"i": school, "n": "RolesPresetFlag"},
                ),
                (
                    USER_SQL,
                    {
                        "id": admin,
                        "s": school,
                        "email": "p@roles.local",
                        "u": "p_user",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (ROLE_SQL, {"i": role, "s": school, "n": "Plain", "sa": False}),
                (GRANT_SQL, {"r": role, "p": "roles.view", "sc": "school"}),
                (USER_ROLE_SQL, {"u": admin, "r": role, "s": school}),
            ],
        )
        token, _ = create_access_token(
            user_id=admin, school_id=school, token_version=1, session_id=uuid4()
        )
        headers = {"Authorization": f"Bearer {token}"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.get("/api/v1/roles", headers=headers)
            assert r.status_code == 200, r.text
            plain = next(x for x in r.json() if x["name"] == "Plain")
            assert plain["is_preset"] is False
        await engine.dispose()

    async def test_rename_permission_remove_delete_lifecycle(
        self, migrated_url: str, monkeypatch
    ) -> None:
        app, engine = _authed_app(monkeypatch, migrated_url)
        school, admin, role = uuid4(), uuid4(), uuid4()
        await _seed(
            migrated_url,
            [
                (
                    "INSERT INTO schools (id, name) VALUES (:i, :n) ON CONFLICT (id) DO NOTHING",
                    {"i": school, "n": "RolesReshape"},
                ),
                (
                    USER_SQL,
                    {
                        "id": admin,
                        "s": school,
                        "email": "r@roles.local",
                        "u": "r_user",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (ROLE_SQL, {"i": role, "s": school, "n": "Clerk", "sa": False}),
                (GRANT_SQL, {"r": role, "p": "roles.view", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "roles.manage", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "roles.delete", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "permissions.view", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "users.view", "sc": "school"}),
                (GRANT_SQL, {"r": role, "p": "users.edit", "sc": "school"}),
                (USER_ROLE_SQL, {"u": admin, "r": role, "s": school}),
            ],
        )
        token, _ = create_access_token(
            user_id=admin, school_id=school, token_version=1, session_id=uuid4()
        )
        headers = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            # create a custom role with two grants
            r = await c.post(
                "/api/v1/roles",
                headers={**headers, "Idempotency-Key": str(uuid4())},
                json={
                    "name": "Temp",
                    "permission_ids": [["students.view", "school"], ["reports.view", "school"]],
                },
            )
            assert r.status_code == 201, r.text
            temp = r.json()
            assert sorted(p["code"] for p in temp["permissions"]) == [
                "reports.view",
                "students.view",
            ]

            # rename + describe
            r = await c.patch(
                f"/api/v1/roles/{temp['id']}",
                headers={**headers, "Idempotency-Key": str(uuid4())},
                json={"name": "Temp-Renamed", "description": "now it has a purpose"},
            )
            assert r.status_code == 200, r.text
            assert r.json()["name"] == "Temp-Renamed"
            assert r.json()["description"] == "now it has a purpose"

            # duplicate name → 409
            r = await c.patch(
                f"/api/v1/roles/{temp['id']}",
                headers={**headers, "Idempotency-Key": str(uuid4())},
                json={"name": "Clerk"},
            )
            assert r.status_code == 409, r.text

            # remove one permission
            r = await c.delete(
                f"/api/v1/roles/{temp['id']}/permissions/students.view",
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert r.status_code == 204, r.text
            r = await c.get("/api/v1/roles", headers=headers)
            renamed = next(x for x in r.json() if x["name"] == "Temp-Renamed")
            assert sorted(p["code"] for p in renamed["permissions"]) == ["reports.view"]

            # delete the (now custom, non-preset) role
            r = await c.delete(
                f"/api/v1/roles/{temp['id']}",
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert r.status_code == 204, r.text
            r = await c.get("/api/v1/roles", headers=headers)
            assert not any(x["id"] == temp["id"] for x in r.json())
        await engine.dispose()

    async def test_preset_and_super_admin_are_protected_from_delete(
        self, migrated_url: str, monkeypatch
    ) -> None:
        app, engine = _authed_app(monkeypatch, migrated_url)
        school, admin, minion, viewer, preset, sa_role = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        await _seed(
            migrated_url,
            [
                (
                    "INSERT INTO schools (id, name) VALUES (:i, :n) ON CONFLICT (id) DO NOTHING",
                    {"i": school, "n": "RolesProtect"},
                ),
                (
                    USER_SQL,
                    {
                        "id": admin,
                        "s": school,
                        "email": "k@roles.local",
                        "u": "k_user",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (
                    USER_SQL,
                    {
                        "id": minion,
                        "s": school,
                        "email": "m@roles.local",
                        "u": "m_user",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (ROLE_SQL, {"i": viewer, "s": school, "n": "Viewer", "sa": False}),
                (GRANT_SQL, {"r": viewer, "p": "roles.view", "sc": "school"}),
                (USER_ROLE_SQL, {"u": minion, "r": viewer, "s": school}),
                (
                    PRESET_ROLE_SQL,
                    {
                        "i": preset,
                        "s": school,
                        "n": "Bursar Mk II",
                        "sa": False,
                        "d": "custom-ish preset",
                    },
                ),
                (ROLE_SQL, {"i": sa_role, "s": school, "n": "Top Dog", "sa": True}),
                (GRANT_SQL, {"r": preset, "p": "roles.view", "sc": "school"}),
                (GRANT_SQL, {"r": preset, "p": "roles.manage", "sc": "school"}),
                (GRANT_SQL, {"r": preset, "p": "roles.delete", "sc": "school"}),
                (GRANT_SQL, {"r": preset, "p": "users.view", "sc": "school"}),
                (GRANT_SQL, {"r": preset, "p": "users.edit", "sc": "school"}),
                (USER_ROLE_SQL, {"u": admin, "r": preset, "s": school}),
            ],
        )
        token, _ = create_access_token(
            user_id=admin, school_id=school, token_version=1, session_id=uuid4()
        )
        headers = {"Authorization": f"Bearer {token}"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.delete(
                f"/api/v1/roles/{preset}", headers={**headers, "Idempotency-Key": str(uuid4())}
            )
            assert r.status_code == 422, r.text
            r = await c.delete(
                f"/api/v1/roles/{sa_role}", headers={**headers, "Idempotency-Key": str(uuid4())}
            )
            assert r.status_code == 422, r.text

            # a user without roles.delete → 403 (and the gate fires before
            # any role lookup, so even a nonexistent role is safe to probe)
            minion_token, _ = create_access_token(
                user_id=minion, school_id=school, token_version=1, session_id=uuid4()
            )
            r = await c.delete(
                f"/api/v1/roles/{uuid4()}",
                headers={
                    "Authorization": f"Bearer {minion_token}",
                    "Idempotency-Key": str(uuid4()),
                },
            )
            assert r.status_code == 403, r.text
        await engine.dispose()

    async def test_super_admin_role_grants_are_immutable(
        self, migrated_url: str, monkeypatch
    ) -> None:
        """A roles.manage holder must not be able to strip or add grants on the
        Super Admin role (the one role whose grant set is bootstrap constant) —
        otherwise a delegated admin could delete `roles.manage`/`users.edit`
        from it and lock the school out of role administration. Mirrors the
        rename/delete guards and the assign_role_to_user escalation check."""
        app, engine = _authed_app(monkeypatch, migrated_url)
        school, admin, viewer, preset, sa_role = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        await _seed(
            migrated_url,
            [
                (
                    "INSERT INTO schools (id, name) VALUES (:i, :n) ON CONFLICT (id) DO NOTHING",
                    {"i": school, "n": "RolesGrantsImmutable"},
                ),
                (
                    USER_SQL,
                    {
                        "id": admin,
                        "s": school,
                        "email": "g@roles.local",
                        "u": "g_user",
                        "pw": "x",
                        "sa": False,
                    },
                ),
                (ROLE_SQL, {"i": viewer, "s": school, "n": "Viewer", "sa": False}),
                (GRANT_SQL, {"r": viewer, "p": "roles.view", "sc": "school"}),
                (GRANT_SQL, {"r": viewer, "p": "students.view", "sc": "school"}),
                (
                    PRESET_ROLE_SQL,
                    {
                        "i": preset,
                        "s": school,
                        "n": "Manager Mk II",
                        "sa": False,
                        "d": "custom-ish preset",
                    },
                ),
                (ROLE_SQL, {"i": sa_role, "s": school, "n": "Top Dog", "sa": True}),
                (GRANT_SQL, {"r": preset, "p": "roles.manage", "sc": "school"}),
                (GRANT_SQL, {"r": preset, "p": "users.edit", "sc": "school"}),
                (USER_ROLE_SQL, {"u": admin, "r": preset, "s": school}),
                (GRANT_SQL, {"r": sa_role, "p": "roles.manage", "sc": "school"}),
                (GRANT_SQL, {"r": sa_role, "p": "users.edit", "sc": "school"}),
            ],
        )
        token, _ = create_access_token(
            user_id=admin, school_id=school, token_version=1, session_id=uuid4()
        )
        headers = {"Authorization": f"Bearer {token}"}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            # removing a grant from the super admin role → refused, grant intact
            r = await c.delete(
                f"/api/v1/roles/{sa_role}/permissions/roles.manage",
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert r.status_code == 422, r.text
            # adding a grant to the super admin role → refused
            r = await c.post(
                f"/api/v1/roles/{sa_role}/permissions",
                json={"permission_codes": ["results.approve"], "scope_type": "school"},
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert r.status_code == 422, r.text
            # a NON-super-admin role is still mutable — only the SA guard blocks
            r = await c.delete(
                f"/api/v1/roles/{viewer}/permissions/students.view",
                headers={**headers, "Idempotency-Key": str(uuid4())},
            )
            assert r.status_code == 204, r.text
        # the SA role's grant set was never touched
        async with engine.begin() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT permission_code FROM role_permissions "
                        "WHERE role_id = :r ORDER BY permission_code"
                    ),
                    {"r": sa_role},
                )
            ).all()
            assert [x[0] for x in rows] == ["roles.manage", "users.edit"]
        await engine.dispose()


class TestPresetSeeding:
    """The U1 migration seeds the four preset roles into the school that
    exists at migration time (the seed school), each with its bundle."""

    async def test_seed_school_gets_presets_with_bundles(self, migrated_url: str) -> None:
        seed_school = UUID("00000000-0000-7000-8000-000000000001")
        engine = create_async_engine(migrated_url)
        async with engine.begin() as conn:
            # all four presets exist, marked preset, with grants
            rows = (
                await conn.execute(
                    text(
                        "SELECT r.name, r.is_preset, r.is_super_admin, count(rp.permission_code) "
                        "FROM roles r LEFT JOIN role_permissions rp ON rp.role_id = r.id "
                        "WHERE r.school_id = :s GROUP BY r.id ORDER BY r.name"
                    ).bindparams(s=seed_school)
                )
            ).all()
            by_name = {name: (preset, sa, n) for name, preset, sa, n in rows}
            assert set(by_name) >= {"Administrator", "Teacher", "Registrar", "Examiner"}
            for name, (_p, _sa, n) in by_name.items():
                if name != "Super Admin":
                    assert n > 0, f"{name} has no grants"

            registrar = (
                (
                    await conn.execute(
                        text(
                            "SELECT rp.permission_code FROM roles r "
                            "JOIN role_permissions rp ON rp.role_id = r.id "
                            "WHERE r.school_id = :s AND r.name = 'Registrar'"
                        ).bindparams(s=seed_school)
                    )
                )
                .scalars()
                .all()
            )
            assert "enrolments.create" in registrar

            teacher = (
                (
                    await conn.execute(
                        text(
                            "SELECT rp.permission_code FROM roles r "
                            "JOIN role_permissions rp ON rp.role_id = r.id "
                            "WHERE r.school_id = :s AND r.name = 'Teacher'"
                        ).bindparams(s=seed_school)
                    )
                )
                .scalars()
                .all()
            )
            assert "scores.enter" in teacher
            assert "results.publish" not in teacher
        await engine.dispose()

    async def test_new_roles_can_be_granted(self, migrated_url: str, monkeypatch) -> None:
        """The seeded presets are plain roles: a super-admin can assign one to
        a user and the user's effective permissions follow the bundle."""
        seed_school = UUID("00000000-0000-7000-8000-000000000001")
        app, engine = _authed_app(monkeypatch, migrated_url)
        sa, teacher = uuid4(), uuid4()
        # The seed school's Super Admin role (fixed id from migration 0002);
        # SA power flows THROUGH the role, so the actor must hold it.
        sa_role = UUID("00000000-0000-7000-8000-000000001001")
        await _seed(
            migrated_url,
            [
                (
                    USER_SQL,
                    {
                        "id": sa,
                        "s": seed_school,
                        "email": "sa@roles.local",
                        "u": "sa_user",
                        "pw": "x",
                        "sa": True,
                    },
                ),
                (USER_ROLE_SQL, {"u": sa, "r": sa_role, "s": seed_school}),
                (
                    USER_SQL,
                    {
                        "id": teacher,
                        "s": seed_school,
                        "email": "t@roles.local",
                        "u": "t_user",
                        "pw": "x",
                        "sa": False,
                    },
                ),
            ],
        )
        sa_token, _ = create_access_token(
            user_id=sa, school_id=seed_school, token_version=1, session_id=uuid4()
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.get("/api/v1/roles", headers={"Authorization": f"Bearer {sa_token}"})
            assert r.status_code == 200, r.text
            teacher_role = next(x for x in r.json() if x["name"] == "Teacher")
            assert teacher_role["is_preset"] is True

            r = await c.post(
                f"/api/v1/users/{teacher}/roles",
                headers={"Authorization": f"Bearer {sa_token}", "Idempotency-Key": str(uuid4())},
                json={"role_id": teacher_role["id"]},
            )
            assert r.status_code == 200, r.text

            teacher_token, _ = create_access_token(
                user_id=teacher, school_id=seed_school, token_version=1, session_id=uuid4()
            )
            r = await c.get(
                "/api/v1/auth/users/me", headers={"Authorization": f"Bearer {teacher_token}"}
            )
            assert r.status_code == 200, r.text
            codes = {p["code"] for p in r.json()["effective_permissions"]}
            assert {"students.view", "scores.enter", "reports.view"} <= codes
            assert "results.publish" not in codes
        await engine.dispose()
