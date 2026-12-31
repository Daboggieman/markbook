"""Dashboard API tests (Phase 8, 2026-12-28) — direct HTTP for the new
`GET /api/v1/dashboard/summary` endpoint.

Pin the permission-gated contract: each component appears only when the
actor holds the matching permission; a limited role gets a partial summary,
never a 403. Raw-SQL seeding follows tests/api/test_academic_api.py
(no test factory is imported).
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

FULL_PERMS = (
    "students.view",
    "academic.view",
    "assessments.view",
    "scores.review",
    "results.approve",
    "results.lock",
    "results.publish",
    "audit_logs.view",
    "devices.manage",
)


@dataclass
class World:
    maker: async_sessionmaker
    client: AsyncClient | None = None
    school_id: UUID | None = None
    admin_token: str = ""
    reviewer_token: str = ""
    auditor_token: str = ""


async def _seed_world(maker: async_sessionmaker) -> World:
    school, admin, reviewer, auditor = uuid4(), uuid4(), uuid4(), uuid4()
    admin_role, reviewer_role, auditor_role = uuid4(), uuid4(), uuid4()
    session_, term_, class_, subject_ = uuid4(), uuid4(), uuid4(), uuid4()
    level_ = uuid4()
    guardian = uuid4()
    a1, a2, a3, a4, a5 = (uuid4(), uuid4(), uuid4(), uuid4(), uuid4())
    device_pending, device_ok = uuid4(), uuid4()
    section_ids = [uuid4() for _ in range(5)]

    rows: list[tuple[str, dict[str, object]]] = []
    rows.append(("INSERT INTO schools (id, name) VALUES (:id, 'Dash school')", {"id": school}))
    for user, full_name in ((admin, "Ada Admin"), (reviewer, None), (auditor, None)):
        rows.append(
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count, full_name) "
                "VALUES (:id, :s, :email, :username, 'x', false, 'active', 1, 0, :fn)",
                {
                    "id": user,
                    "s": school,
                    "email": f"{user.hex[:8]}@dash.local",
                    "username": f"u{user.hex[:8]}",
                    "fn": full_name,
                },
            )
        )
    for role_id, name in (
        (admin_role, "Dash admin"),
        (reviewer_role, "Dash reviewer"),
        (auditor_role, "Dash auditor"),
    ):
        rows.append(
            (
                "INSERT INTO roles (id, school_id, name) VALUES (:id, :s, :n)",
                {"id": role_id, "s": school, "n": name},
            )
        )
    for code in FULL_PERMS:
        rows.append(
            (
                "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
                "VALUES (:r, :p, 'school')",
                {"r": admin_role, "p": code},
            )
        )
    for code in ("scores.review", "assessments.view"):
        rows.append(
            (
                "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
                "VALUES (:r, :p, 'school')",
                {"r": reviewer_role, "p": code},
            )
        )
    rows.append(
        (
            "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
            "VALUES (:r, :p, 'school')",
            {"r": auditor_role, "p": "audit_logs.view"},
        )
    )
    for user, role in (
        (admin, admin_role),
        (reviewer, reviewer_role),
        (auditor, auditor_role),
    ):
        rows.append(
            (
                "INSERT INTO user_roles (user_id, role_id, school_id) VALUES (:u, :r, :s)",
                {"u": user, "r": role, "s": school},
            )
        )
    rows.append(
        (
            "INSERT INTO academic_sessions (id, school_id, name, is_current) "
            "VALUES (:id, :s, '2025/2026', true)",
            {"id": session_, "s": school},
        )
    )
    rows.append(
        (
            "INSERT INTO terms (id, school_id, session_id, name, ordinal) "
            "VALUES (:id, :s, :a, 'First Term', 1)",
            {"id": term_, "s": school, "a": session_},
        )
    )
    rows.append(
        (
            "INSERT INTO educational_levels (id, school_id, name, ordinal) "
            "VALUES (:id, :s, 'JSS', 1)",
            {"id": level_, "s": school},
        )
    )
    rows.append(
        (
            "INSERT INTO classes (id, school_id, level_id, name, ordinal) "
            "VALUES (:id, :s, :l, 'JSS 1', 1)",
            {"id": class_, "s": school, "l": level_},
        )
    )
    rows.append(
        (
            "INSERT INTO subjects (id, school_id, name, code) "
            "VALUES (:id, :s, 'Mathematics', 'MATH')",
            {"id": subject_, "s": school},
        )
    )
    for i, section_id in enumerate(section_ids, start=1):
        rows.append(
            (
                "INSERT INTO sections (id, school_id, class_id, name) "
                "VALUES (:id, :s, :c, :n)",
                {"id": section_id, "s": school, "c": class_, "n": f"Section {i}"},
            )
        )
    rows.extend(
        [
            (
                "INSERT INTO students (id, school_id, first_name, last_name, admission_no) "
                "VALUES (:id, :s, 'Adaeze', 'Okafor', 'ADM-1')",
                {"id": uuid4(), "s": school},
            ),
            (
                "INSERT INTO students (id, school_id, first_name, last_name, admission_no) "
                "VALUES (:id, :s, 'Chidi', 'Bello', 'ADM-2')",
                {"id": uuid4(), "s": school},
            ),
        ]
    )
    rows.append(
        (
            "INSERT INTO guardians (id, school_id, name, phone) "
            "VALUES (:id, :s, 'Ngozi Okafor', '0700000000')",
            {"id": guardian, "s": school},
        )
    )
    rows.append(
        (
            "INSERT INTO student_guardians (student_id, guardian_id, school_id) "
            "VALUES ((SELECT id FROM students WHERE school_id = :s LIMIT 1), :g, :s)",
            {"g": guardian, "s": school},
        )
    )
    assessment_seeds = (
        ("submitted", a1),
        ("under_review", a2),
        ("approved", a3),
        ("locked", a4),
        ("draft", a5),
    )
    for seed, section_id in zip(assessment_seeds, section_ids, strict=True):
        state, assessment = seed
        rows.append(
            (
                "INSERT INTO assessments (id, school_id, term_id, class_id, section_id, "
                "subject_id, workflow_state) VALUES (:id, :s, :t, :c, :sec, :sub, :w)",
                {"id": assessment, "s": school, "t": term_, "c": class_, "sec": section_id,
                 "sub": subject_, "w": state},
            )
        )
    rows.append(
        (
            "INSERT INTO devices (id, user_id, school_id, label, platform, "
            "pending_approval) VALUES (:id, :u, :s, 'Lab browser', 'web', true)",
            {"id": device_pending, "u": admin, "s": school},
        )
    )
    rows.append(
        (
            "INSERT INTO devices (id, user_id, school_id, label, platform, "
            "pending_approval) VALUES (:id, :u, :s, 'Trusted', 'web', false)",
            {"id": device_ok, "u": admin, "s": school},
        )
    )
    audit_events = [
        (uuid4(), "workflow.approve", "now() - interval '1 minute'"),
        (uuid4(), "documents.downloaded", "now()"),
    ]
    for event_id, action, at in audit_events:
        rows.append(
            (
                "INSERT INTO audit_events (id, school_id, actor_id, action, at, hash) "
                "VALUES (:id, :s, :a, :act, " + at + ", :h)",
                {
                    "id": event_id,
                    "s": school,
                    "a": admin,
                    "act": action,
                    "h": f"{action}".encode(),
                },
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
        maker=maker,
        school_id=school,
        client=None,
        admin_token=token(admin),
        reviewer_token=token(reviewer),
        auditor_token=token(auditor),
    )


@pytest.fixture
async def world(migrated_url: str, monkeypatch):
    """App wired at the testcontainer DB + one seeded school with 3 roles."""
    engine = create_async_engine(migrated_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    from app.main import create_app

    w = await _seed_world(maker)
    app = create_app()
    w.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    yield w
    await w.client.aclose()


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_admin_summary_is_complete(world: World) -> None:
    r = await world.client.get("/api/v1/dashboard/summary", headers=auth(world.admin_token))
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["students_total"] == 2
    assert body["guardians_total"] == 1
    assert body["classes_total"] == 1
    assert body["subjects_total"] == 1
    assert body["assessments_total"] == 5
    assert body["current_session"]["name"] == "2025/2026"
    assert body["pending_reviews"] == {"submitted": 1, "under_review": 1}

    keys = {q["key"]: q for q in body["things_to_review"]}
    assert set(keys) == {"review", "approve", "lock", "publish", "devices"}
    assert keys["review"] == {
        "key": "review",
        "label": "Assessments ready to start review",
        "href": "/assessments",
        "workflow_state": "submitted",
        "count": 1,
    }
    assert keys["approve"]["count"] == 1
    assert keys["lock"]["count"] == 1
    assert keys["publish"]["count"] == 1
    assert keys["devices"]["count"] == 1

    labels = [a["label"] for a in body["recent_activity"]]
    assert labels == ["Downloaded a document", "Approved results"]
    assert body["recent_activity"][0]["actor_name"] == "Ada Admin"


async def test_reviewer_sees_pipeline_only(world: World) -> None:
    r = await world.client.get("/api/v1/dashboard/summary", headers=auth(world.reviewer_token))
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["students_total"] is None
    assert body["guardians_total"] is None
    assert body["current_session"] is None
    assert body["classes_total"] is None
    assert body["subjects_total"] is None
    assert body["assessments_total"] == 5  # assessments.view held
    assert body["pending_reviews"] == {"submitted": 1, "under_review": 1}
    assert [q["key"] for q in body["things_to_review"]] == ["review"]
    assert body["recent_activity"] is None


async def test_auditor_sees_activity_only(world: World) -> None:
    r = await world.client.get("/api/v1/dashboard/summary", headers=auth(world.auditor_token))
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["students_total"] is None
    assert body["pending_reviews"] is None
    assert body["things_to_review"] == []
    assert len(body["recent_activity"]) == 2


async def test_summary_requires_a_bearer(world: World) -> None:
    r = await world.client.get("/api/v1/dashboard/summary")
    assert r.status_code == 401
