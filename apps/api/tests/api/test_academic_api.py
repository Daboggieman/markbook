"""Academic API tests (Phase 8 reverify, 2026-12-18) - direct HTTP for the
academic router.

The academic router was previously proven only *reachable* by the
route-coverage guard; its behavior lived in tests/db/test_academic.py at the
service/repository level. These pin the HTTP contract end to end: session/
term/level/class/section/subject/class-subject CRUD, the one-live-enrolment
invariant, teacher assignments, the end-to-end promotion run (savepoint
shape + duplicate-decision 409), and the academic.manage RBAC gate.
"""
# ruff: noqa: S608  - fixed literal SQL seeding against the testcontainer owner.

from dataclasses import dataclass, field
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.identity.tokens import create_access_token
from app.platform import db as platform_db

pytestmark = pytest.mark.db

ACADEMIC_PERMS = ("academic.view", "academic.manage")


@dataclass
class World:
    maker: async_sessionmaker
    client: AsyncClient | None = None
    school_id: UUID | None = None
    admin_token: str = ""
    teacher_token: str = ""
    session_id: UUID | None = None
    level_id: UUID | None = None
    class_ids: list[UUID] = field(default_factory=list)
    subject_ids: list[UUID] = field(default_factory=list)
    student_ids: list[UUID] = field(default_factory=list)

    def auth(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())}


async def _seed_world(maker: async_sessionmaker) -> World:
    rows: list[tuple[str, dict[str, object]]] = []

    school, admin, teacher = uuid4(), uuid4(), uuid4()
    admin_role, teacher_role = uuid4(), uuid4()
    level, class1, class2 = uuid4(), uuid4(), uuid4()
    session_, term = uuid4(), uuid4()
    subject = uuid4()
    class_subject = uuid4()
    student1, student2, student3 = uuid4(), uuid4(), uuid4()
    enrol1, enrol2, enrol3 = uuid4(), uuid4(), uuid4()

    rows.append(("INSERT INTO schools (id, name) VALUES (:id, 'Academic school')", {"id": school}))
    for user in (admin, teacher):
        rows.append(
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :s, :email, :username, 'x', false, 'active', 1, 0)",
                {
                    "id": user,
                    "s": school,
                    "email": f"{user.hex[:8]}@ac.local",
                    "username": f"u{user.hex[:8]}",
                },
            )
        )
    for role_id, name in ((admin_role, "Admin"), (teacher_role, "Teacher")):
        rows.append(
            (
                "INSERT INTO roles (id, school_id, name) VALUES (:id, :s, :n)",
                {"id": role_id, "s": school, "n": name},
            )
        )
    for code in ACADEMIC_PERMS:
        rows.append(
            (
                "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
                "VALUES (:r, :p, 'school')",
                {"r": admin_role, "p": code},
            )
        )
    rows.append(
        (
            "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
            "VALUES (:r, :p, 'school')",
            {"r": teacher_role, "p": "academic.view"},
        )
    )

    rows.extend(
        [
            (
                "INSERT INTO user_roles (user_id, role_id, school_id) VALUES (:u, :r, :s)",
                {"u": admin, "r": admin_role, "s": school},
            ),
            (
                "INSERT INTO user_roles (user_id, role_id, school_id) VALUES (:u, :r, :s)",
                {"u": teacher, "r": teacher_role, "s": school},
            ),
            (
                "INSERT INTO educational_levels (id, school_id, name, ordinal) "
                "VALUES (:id, :s, 'JSS', 2)",
                {"id": level, "s": school},
            ),
            (
                "INSERT INTO classes (id, school_id, level_id, name, ordinal) "
                "VALUES (:id, :s, :l, 'JSS 1', 1)",
                {"id": class1, "s": school, "l": level},
            ),
            (
                "INSERT INTO classes (id, school_id, level_id, name, ordinal) "
                "VALUES (:id, :s, :l, 'JSS 2', 2)",
                {"id": class2, "s": school, "l": level},
            ),
            (
                "INSERT INTO subjects (id, school_id, name, code) "
                "VALUES (:id, :s, 'Mathematics', 'MATH')",
                {"id": subject, "s": school},
            ),
            (
                "INSERT INTO class_subjects (id, school_id, class_id, subject_id) "
                "VALUES (:id, :s, :c, :sub)",
                {"id": class_subject, "s": school, "c": class1, "sub": subject},
            ),
            (
                "INSERT INTO academic_sessions (id, school_id, name, is_current) "
                "VALUES (:id, :s, '2025/2026', true)",
                {"id": session_, "s": school},
            ),
            (
                "INSERT INTO terms (id, school_id, session_id, name, ordinal) "
                "VALUES (:id, :s, :a, 'First Term', 1)",
                {"id": term, "s": school, "a": session_},
            ),
        ]
    )
    for student, fn, ln, adm in (
        (student1, "Adaeze", "Okafor", "ADM-1"),
        (student2, "Chidi", "Bello", "ADM-2"),
        (student3, "Kelechi", "Yusuf", "ADM-3"),
    ):
        rows.append(
            (
                "INSERT INTO students (id, school_id, first_name, last_name, admission_no, "
                "status) VALUES (:id, :s, :fn, :ln, :adm, 'active')",
                {"id": student, "s": school, "fn": fn, "ln": ln, "adm": adm},
            )
        )
    for enrol, student, c in (
        (enrol1, student1, class1),
        (enrol2, student2, class1),
        (enrol3, student3, class2),
    ):
        rows.append(
            (
                "INSERT INTO enrolments (id, school_id, student_id, session_id, class_id, "
                "status) VALUES (:id, :s, :st, :a, :c, 'enrolled')",
                {"id": enrol, "s": school, "st": student, "a": session_, "c": c},
            )
        )
    async with maker() as s:
        for stmt, params in rows:
            await s.execute(text(stmt), params)
        await s.commit()

    admin_token, _ = create_access_token(
        user_id=admin, school_id=school, token_version=1, session_id=uuid4()
    )
    teacher_token, _ = create_access_token(
        user_id=teacher, school_id=school, token_version=1, session_id=uuid4()
    )
    return World(
        maker=maker,
        school_id=school,
        admin_token=admin_token,
        teacher_token=teacher_token,
        session_id=session_,
        level_id=level,
        class_ids=[class1, class2],
        subject_ids=[subject],
        student_ids=[student1, student2, student3],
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


class TestSessionsAndTerms:
    async def test_list_and_create_session(self, world) -> None:
        listed = await world.client.get(
            "/api/v1/academic-sessions", headers=world.auth(world.admin_token)
        )
        assert listed.status_code == 200
        assert any(s["name"] == "2025/2026" and s["is_current"] for s in listed.json())

        created = await world.client.post(
            "/api/v1/academic-sessions",
            json={"name": "2026/2027", "is_current": True},
            headers=world.auth(world.admin_token),
        )
        assert created.status_code == 201
        body = created.json()
        assert body["is_current"] is True

        # The new current session cleared the old one.
        again = await world.client.get(
            "/api/v1/academic-sessions", headers=world.auth(world.admin_token)
        )
        cur = [s["name"] for s in again.json() if s["is_current"]]
        assert cur == ["2026/2027"]

    async def test_create_without_key_is_refused(self, world) -> None:
        """Option A (spec §8): an authorized caller omitting the Idempotency-Key
        is refused with a native missing-header 422 before the route body runs."""
        r = await world.client.post(
            "/api/v1/academic-sessions",
            json={"name": "2027/2028", "is_current": False},
            headers={"Authorization": f"Bearer {world.admin_token}"},  # no key
        )
        assert r.status_code == 422, r.text
        assert any(e["loc"] == ["header", "Idempotency-Key"] for e in r.json()["detail"])

    async def test_duplicate_session_name_conflicts(self, world) -> None:
        r = await world.client.post(
            "/api/v1/academic-sessions",
            json={"name": "2025/2026"},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 409
        assert r.json()["code"] == "CONFLICT"

    async def test_terms_list_and_duplicate(self, world) -> None:
        listed = await world.client.get(
            "/api/v1/terms",
            params={"session_id": str(world.session_id)},
            headers=world.auth(world.admin_token),
        )
        assert listed.status_code == 200
        assert [t["name"] for t in listed.json()] == ["First Term"]

        dup = await world.client.post(
            "/api/v1/terms",
            json={"session_id": str(world.session_id), "name": "First Term", "ordinal": 1},
            headers=world.auth(world.admin_token),
        )
        assert dup.status_code == 409


class TestStructure:
    async def test_levels_classes_sections_subjects(self, world) -> None:
        levels = await world.client.get(
            "/api/v1/educational-levels", headers=world.auth(world.admin_token)
        )
        assert [lv["name"] for lv in levels.json()] == ["JSS"]

        classes = await world.client.get("/api/v1/classes", headers=world.auth(world.admin_token))
        assert [c["name"] for c in classes.json()] == ["JSS 1", "JSS 2"]

        section = await world.client.post(
            "/api/v1/sections",
            json={"class_id": str(world.class_ids[0]), "name": "A"},
            headers=world.auth(world.admin_token),
        )
        assert section.status_code == 201
        sect_list = await world.client.get(
            "/api/v1/sections",
            params={"class_id": str(world.class_ids[0])},
            headers=world.auth(world.admin_token),
        )
        assert [x["name"] for x in sect_list.json()] == ["A"]

        dup_sect = await world.client.post(
            "/api/v1/sections",
            json={"class_id": str(world.class_ids[0]), "name": "A"},
            headers=world.auth(world.admin_token),
        )
        assert dup_sect.status_code == 409

        subj = await world.client.post(
            "/api/v1/subjects",
            json={"name": "English", "code": "ENG"},
            headers=world.auth(world.admin_token),
        )
        assert subj.status_code == 201
        assert subj.json()["code"] == "ENG"

        dup_subj = await world.client.post(
            "/api/v1/subjects",
            json={"name": "English", "code": "ENG"},
            headers=world.auth(world.admin_token),
        )
        assert dup_subj.status_code == 409
        assert dup_subj.json()["code"] == "CONFLICT"

    async def test_class_subjects_create_duplicate_and_list(self, world) -> None:
        new = await world.client.post(
            "/api/v1/subjects",
            json={"name": "Physics"},
            headers=world.auth(world.admin_token),
        )
        pid = new.json()["id"]

        cs = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": str(world.class_ids[0]), "subject_id": pid},
            headers=world.auth(world.admin_token),
        )
        assert cs.status_code == 201
        assert cs.json()["is_optional"] is False

        dup = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": str(world.class_ids[0]), "subject_id": pid},
            headers=world.auth(world.admin_token),
        )
        assert dup.status_code == 409

        listed = await world.client.get(
            "/api/v1/class-subjects",
            params={"class_id": str(world.class_ids[0])},
            headers=world.auth(world.admin_token),
        )
        names = {x["subject_id"]: None for x in listed.json()}
        assert str(world.subject_ids[0]) in names and pid in names


class TestEnrolments:
    async def test_one_live_enrolment_per_session(self, world) -> None:
        first = await world.client.post(
            "/api/v1/enrolments",
            json={
                "student_id": str(world.student_ids[2]),
                "session_id": str(world.session_id),
                "class_id": str(world.class_ids[0]),
            },
            headers=world.auth(world.admin_token),
        )
        assert first.status_code == 409
        assert first.json()["code"] == "CONFLICT"

    async def test_enrolment_creates_subject_enrolments(self, world) -> None:
        # student3 is currently in JSS 2; re-enrol them into the OTHER class
        # of a fresh second session created via API is covered by promotion.
        # Here: enroiling into the same session conflicts, so verify the
        # subject-enrolment fan-out through a brand-new session.
        new_session = await world.client.post(
            "/api/v1/academic-sessions",
            json={"name": "2027/2028"},
            headers=world.auth(world.admin_token),
        )
        sid = new_session.json()["id"]
        r = await world.client.post(
            "/api/v1/enrolments",
            json={
                "student_id": str(world.student_ids[2]),
                "session_id": sid,
                "class_id": str(world.class_ids[0]),
            },
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        body = r.json()
        assert body["status"] == "enrolled"
        # One subject_enrolment per class subject offered by JSS 1
        # (Mathematics is seeded; were there none, the fan-out is empty).
        async with world.maker() as s:
            n = (
                await s.execute(
                    text("SELECT count(*) FROM subject_enrolments WHERE enrolment_id = :e"),
                    {"e": body["id"]},
                )
            ).scalar()
        assert n >= 1


class TestAssignments:
    async def test_create_and_list_teacher_assignment(self, world) -> None:
        payload = {
            "teacher_user_id": str(_teacher_user_id(world)),
            "session_id": str(world.session_id),
            "class_id": str(world.class_ids[0]),
            "role": "form",
        }
        r = await world.client.post(
            "/api/v1/teacher-assignments",
            json=payload,
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        assert r.json()["role"] == "form"

        own = await world.client.get(
            "/api/v1/teacher-assignments",
            params={"session_id": str(world.session_id)},
            headers=world.auth(world.teacher_token),
        )
        assert own.status_code == 200
        assert len(own.json()) == 1
        assert own.json()[0]["class_id"] == str(world.class_ids[0])


def _teacher_user_id(world: World) -> UUID:
    from app.identity.tokens import decode_access_token

    return UUID(decode_access_token(world.teacher_token)["sub"])


class TestPromotion:
    async def test_run_promotion_all_decision_branches(self, world) -> None:
        target = await world.client.post(
            "/api/v1/academic-sessions",
            json={"name": "2026/2027"},
            headers=world.auth(world.admin_token),
        )
        to = target.json()["id"]

        r = await world.client.post(
            "/api/v1/promotions/run",
            json={
                "from_session_id": str(world.session_id),
                "to_session_id": to,
                "decisions": [
                    {"student_id": str(world.student_ids[0]), "decision": "promote"},
                    {"student_id": str(world.student_ids[1]), "decision": "repeat"},
                    {"student_id": str(world.student_ids[2]), "decision": "graduate"},
                ],
            },
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 200
        by_id = {o["student_id"]: o for o in r.json()["outcomes"]}
        assert by_id[str(world.student_ids[0])]["to_enrolment_id"] is not None
        assert by_id[str(world.student_ids[0])]["decision"] == "promoted"
        assert by_id[str(world.student_ids[0])]["to_class_id"] == str(world.class_ids[1])
        assert by_id[str(world.student_ids[1])]["to_enrolment_id"] is not None
        assert by_id[str(world.student_ids[1])]["decision"] == "repeated"
        assert by_id[str(world.student_ids[2])]["to_enrolment_id"] is None
        assert by_id[str(world.student_ids[2])]["decision"] == "graduate"
        assert all(o["note"] is None for o in r.json()["outcomes"])

    async def test_promotion_from_equals_to_rejected(self, world) -> None:
        r = await world.client.post(
            "/api/v1/promotions/run",
            json={
                "from_session_id": str(world.session_id),
                "to_session_id": str(world.session_id),
                "decisions": [
                    {"student_id": str(world.student_ids[0]), "decision": "repeat"},
                ],
            },
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 409
        assert r.json()["code"] == "INVALID_STATE_TRANSITION"

    async def test_duplicate_decision_in_one_run_rejected(self, world) -> None:
        target = await world.client.post(
            "/api/v1/academic-sessions",
            json={"name": "2026/2027"},
            headers=world.auth(world.admin_token),
        )
        to = target.json()["id"]
        r = await world.client.post(
            "/api/v1/promotions/run",
            json={
                "from_session_id": str(world.session_id),
                "to_session_id": to,
                "decisions": [
                    {"student_id": str(world.student_ids[0]), "decision": "repeat"},
                    {"student_id": str(world.student_ids[0]), "decision": "promote"},
                ],
            },
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 409
        assert r.json()["code"] == "INVALID_STATE_TRANSITION"


class TestRbac:
    async def test_teacher_without_manage_gets_403(self, world) -> None:
        r = await world.client.post(
            "/api/v1/classes",
            json={"level_id": "00000000-0000-0000-0000-000000000000", "name": "JSS 3"},
            headers=world.auth(world.teacher_token),
        )
        assert r.status_code == 403
        assert r.json()["code"] == "PERMISSION_DENIED"

    async def test_teacher_with_view_can_read(self, world) -> None:
        r = await world.client.get("/api/v1/classes", headers=world.auth(world.teacher_token))
        assert r.status_code == 200


class TestLevelsCrud:
    """Free create/edit/delete of levels (owner decision 2026-12-22; A1)."""

    async def test_create_edit_delete_level(self, world) -> None:
        created = await world.client.post(
            "/api/v1/educational-levels",
            json={"name": "Tertiary", "ordinal": 5},
            headers=world.auth(world.admin_token),
        )
        assert created.status_code == 201
        lid = created.json()["id"]
        assert created.json()["name"] == "Tertiary"
        assert created.json()["version"] == 1

        renamed = await world.client.patch(
            f"/api/v1/educational-levels/{lid}",
            json={"name": "Higher", "ordinal": 6},
            headers=world.auth(world.admin_token),
        )
        assert renamed.status_code == 200
        assert renamed.json()["name"] == "Higher"
        assert renamed.json()["ordinal"] == 6
        assert renamed.json()["version"] == 2

        # Seeded levels may be renamed too — the picker reflects it.
        levels = await world.client.get(
            "/api/v1/educational-levels", headers=world.auth(world.admin_token)
        )
        names = {lv["name"]: lv["id"] for lv in levels.json()}
        assert names["JSS"] == str(world.level_id)
        assert "Higher" in names

        deleted = await world.client.delete(
            f"/api/v1/educational-levels/{lid}", headers=world.auth(world.admin_token)
        )
        assert deleted.status_code == 204
        after = await world.client.get(
            "/api/v1/educational-levels", headers=world.auth(world.admin_token)
        )
        assert "Higher" not in [lv["name"] for lv in after.json()]

    async def test_duplicate_level_name_conflicts(self, world) -> None:
        r = await world.client.post(
            "/api/v1/educational-levels",
            json={"name": "JSS", "ordinal": 9},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 409
        assert r.json()["code"] == "CONFLICT"

        # Renaming onto an existing name conflicts the same way.
        fresh = await world.client.post(
            "/api/v1/educational-levels",
            json={"name": "Tertiary", "ordinal": 5},
            headers=world.auth(world.admin_token),
        )
        dup_rename = await world.client.patch(
            f"/api/v1/educational-levels/{fresh.json()['id']}",
            json={"name": "JSS", "ordinal": 5},
            headers=world.auth(world.admin_token),
        )
        assert dup_rename.status_code == 409

    async def test_delete_level_in_use_is_refused(self, world) -> None:
        """Classes reference JSS, so deleting it must fail with a clear 409."""
        r = await world.client.delete(
            f"/api/v1/educational-levels/{world.level_id}",
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 409
        assert "classes" in r.json()["detail"]


class TestClassSubjectsSections:
    """Sections of a class may offer different subjects (owner 2026-12-22; A5)."""

    async def _section(self, world, class_id: str, name: str) -> str:
        r = await world.client.post(
            "/api/v1/sections",
            json={"class_id": class_id, "name": name},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        return r.json()["id"]

    async def _subject(self, world, name: str) -> str:
        r = await world.client.post(
            "/api/v1/subjects",
            json={"name": name},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        return r.json()["id"]

    async def test_section_scoped_class_subjects(self, world) -> None:
        class_id = str(world.class_ids[0])
        section_a = await self._section(world, class_id, "A")
        section_b = await self._section(world, class_id, "B")
        whole_class_subject = await self._subject(world, "Civic Ed")
        only_a_subject = await self._subject(world, "Art")

        whole = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": class_id, "subject_id": whole_class_subject},
            headers=world.auth(world.admin_token),
        )
        assert whole.status_code == 201
        assert whole.json()["section_id"] is None

        for_a = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": class_id, "subject_id": only_a_subject, "section_id": section_a},
            headers=world.auth(world.admin_token),
        )
        assert for_a.status_code == 201
        assert for_a.json()["section_id"] == section_a

        # Same subject twice for the SAME section → conflict.
        dup_a = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": class_id, "subject_id": only_a_subject, "section_id": section_a},
            headers=world.auth(world.admin_token),
        )
        assert dup_a.status_code == 409
        # The same subject already offered whole-class cannot be re-offered to a section.
        dup_covers = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": class_id, "subject_id": whole_class_subject, "section_id": section_a},
            headers=world.auth(world.admin_token),
        )
        assert dup_covers.status_code == 409
        # But offering the section-only subject to the OTHER section is fine.
        for_b = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": class_id, "subject_id": only_a_subject, "section_id": section_b},
            headers=world.auth(world.admin_token),
        )
        assert for_b.status_code == 201

        # The management list returns every row with its scope.
        listed = await world.client.get(
            "/api/v1/class-subjects",
            params={"class_id": class_id},
            headers=world.auth(world.admin_token),
        )
        rows = listed.json()
        whole_class_rows = {r["subject_id"] for r in rows if r["section_id"] is None}
        assert whole_class_subject in whole_class_rows
        # Art is offered to section A and section B (two rows), never whole-class.
        art_scopes = {r["section_id"] for r in rows if r["subject_id"] == only_a_subject}
        assert art_scopes == {section_a, section_b}
        # seeded Mathematics is offered whole-class by the fixture


class TestEnrolmentSectionScope:
    """subject_enrolments are frozen at enrolment time from the enrolment's
    section scope: whole-class subjects always, plus the section's own (A5)."""

    async def _new_session(self, world, name: str) -> str:
        r = await world.client.post(
            "/api/v1/academic-sessions",
            json={"name": name},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        return r.json()["id"]

    async def _subject_enrolment_count(self, world, enrolment_id: str) -> int:
        async with world.maker() as s:
            return int(
                (
                    await s.execute(
                        text("SELECT count(*) FROM subject_enrolments WHERE enrolment_id = :e"),
                        {"e": enrolment_id},
                    )
                ).scalar()
            )

    async def test_section_student_gets_section_subjects(self, world) -> None:
        class_id = str(world.class_ids[0])
        section_a = await world.client.post(
            "/api/v1/sections",
            json={"class_id": class_id, "name": "A"},
            headers=world.auth(world.admin_token),
        )
        section_a_id = section_a.json()["id"]

        whole_subject = await self._subject(world, "Civic Ed")
        a_only_subject = await self._subject(world, "Art")

        for payload in (
            {"class_id": class_id, "subject_id": whole_subject},
            {
                "class_id": class_id,
                "subject_id": a_only_subject,
                "section_id": section_a_id,
            },
        ):
            r = await world.client.post(
                "/api/v1/class-subjects",
                json=payload,
                headers=world.auth(world.admin_token),
            )
            assert r.status_code == 201

        sid = await self._new_session(world, "2027/2028")
        in_a = await world.client.post(
            "/api/v1/enrolments",
            json={
                "student_id": str(world.student_ids[0]),
                "session_id": sid,
                "class_id": class_id,
                "section_id": section_a_id,
            },
            headers=world.auth(world.admin_token),
        )
        assert in_a.status_code == 201
        # whole-class (seeded Mathematics) + Civic Ed + Art = 3
        assert await self._subject_enrolment_count(world, in_a.json()["id"]) == 3

        sid2 = await self._new_session(world, "2028/2029")
        no_section = await world.client.post(
            "/api/v1/enrolments",
            json={
                "student_id": str(world.student_ids[1]),
                "session_id": sid2,
                "class_id": class_id,
            },
            headers=world.auth(world.admin_token),
        )
        assert no_section.status_code == 201
        # whole-class only: seeded Mathematics + Civic Ed, NOT Art
        assert await self._subject_enrolment_count(world, no_section.json()["id"]) == 2

    async def _subject(self, world, name: str) -> str:
        r = await world.client.post(
            "/api/v1/subjects",
            json={"name": name},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        return r.json()["id"]


class TestEnrolmentGate:
    """U1: POST /enrolments is OR(academic.manage, enrolments.create) — a
    Registrar holding only the dedicated code can enrol without the academic
    management bundle."""

    async def test_registrar_with_enrolments_create_can_enrol(
        self, migrated_url: str, monkeypatch
    ) -> None:
        engine = create_async_engine(migrated_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(platform_db, "_sessionmaker", maker)

        school, registrar, none_user = uuid4(), uuid4(), uuid4()
        reg_role, session_, class_, student, level = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
        queries: list[tuple[str, dict]] = [
            ("INSERT INTO schools (id, name) VALUES (:i, :n)", {"i": school, "n": "Gate school"}),
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:i, :s, :e, :u, 'x', false, 'active', 1, 0)",
                {"i": registrar, "s": school, "e": "reg@gate.local", "u": "reg"},
            ),
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:i, :s, :e, :u, 'x', false, 'active', 1, 0)",
                {
                    "i": none_user,
                    "s": school,
                    "e": "n@gate.local",
                    "u": "nobody",
                },
            ),
            (
                "INSERT INTO roles (id, school_id, name) VALUES (:i, :s, :n)",
                {"i": reg_role, "s": school, "n": "Registrar"},
            ),
            (
                "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
                "VALUES (:r, 'enrolments.create', 'school')",
                {"r": reg_role},
            ),
            (
                "INSERT INTO user_roles (user_id, role_id, school_id, granted_by) "
                "VALUES (:u, :r, :s, NULL)",
                {"u": registrar, "r": reg_role, "s": school},
            ),
            (
                "INSERT INTO academic_sessions (id, school_id, name) VALUES (:i, :s, :n)",
                {"i": session_, "s": school, "n": "2026/2027"},
            ),
            (
                "INSERT INTO educational_levels (id, school_id, name, ordinal) "
                "VALUES (:i, :s, :n, 1)",
                {"i": level, "s": school, "n": "GateX"},
            ),
            (
                "INSERT INTO classes (id, school_id, level_id, name, ordinal) "
                "VALUES (:i, :s, :l, :n, 1)",
                {"i": class_, "s": school, "l": level, "n": "Gate Class"},
            ),
            (
                "INSERT INTO students (id, school_id, first_name, last_name, status) "
                "VALUES (:i, :s, :a, :b, 'active')",
                {"i": student, "s": school, "a": "Ada", "b": "Gate"},
            ),
        ]
        async with maker() as s:
            for sql, params in queries:
                await s.execute(text(sql), params)
            await s.commit()

        async with AsyncClient(
            transport=ASGITransport(
                app=__import__("app.main", fromlist=["create_app"]).create_app()
            ),
            base_url="http://test",
        ) as c:
            reg_token, _ = create_access_token(
                user_id=registrar, school_id=school, token_version=1, session_id=uuid4()
            )
            none_token, _ = create_access_token(
                user_id=none_user, school_id=school, token_version=1, session_id=uuid4()
            )
            payload = {
                "student_id": str(student),
                "session_id": str(session_),
                "class_id": str(class_),
            }
            # Registrar with only enrolments.create → allowed
            r = await c.post(
                "/api/v1/enrolments",
                json=payload,
                headers={"Authorization": f"Bearer {reg_token}", "Idempotency-Key": str(uuid4())},
            )
            assert r.status_code == 201, r.text
            # A user holding neither permission → 403, not a surprise 500
            r = await c.post(
                "/api/v1/enrolments",
                json=payload,
                headers={"Authorization": f"Bearer {none_token}", "Idempotency-Key": str(uuid4())},
            )
            assert r.status_code == 403, r.text
        await engine.dispose()


class TestG2GuardedDeletes:
    """G2 (owner brief 2026-12-27): every 3-dot row delete is backed by a
    guarded DELETE endpoint. Guards refuse (409) while history references the
    row — a delete can never silently destroy enrolments / subject enrolments /
    results (spec "history is not writable")."""

    async def _seed_subject_enrolment(
        self, world: World, subject_id: UUID, class_id: UUID
    ) -> None:
        """Link one existing enrolment of `class_id` into that class's
        `subject_id` class-subject — giving the subject real history."""
        async with world.maker() as s:
            enr = await s.execute(
                text(
                    "SELECT id FROM enrolments WHERE school_id = :s AND class_id = :c LIMIT 1"
                ),
                {"s": world.school_id, "c": class_id},
            )
            enr_id = enr.scalar_one()
            cs = await s.execute(
                text(
                    "SELECT id FROM class_subjects WHERE school_id = :s "
                    "AND class_id = :c AND subject_id = :sub LIMIT 1"
                ),
                {"s": world.school_id, "c": class_id, "sub": subject_id},
            )
            cs_id = cs.scalar_one()
            await s.execute(
                text(
                    "INSERT INTO subject_enrolments (id, school_id, enrolment_id, "
                    "class_subject_id) VALUES (:id, :s, :e, :cs)"
                ),
                {"id": uuid4(), "s": world.school_id, "e": enr_id, "cs": cs_id},
            )
            await s.commit()

    async def test_session_in_use_is_refused(self, world) -> None:
        r = await world.client.delete(
            f"/api/v1/academic-sessions/{world.session_id}",
            headers=world.auth(world.admin_token),
        )
        # the seed session has a term AND enrolments — either guard fires first
        assert r.status_code == 409
        assert "Session in use" in r.json()["detail"]

    async def test_class_in_use_is_refused_pristine_deletes(self, world) -> None:
        r = await world.client.delete(
            f"/api/v1/classes/{world.class_ids[0]}",
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 409
        assert "enrolments" in r.json()["detail"]

        created = await world.client.post(
            "/api/v1/classes",
            json={"level_id": str(world.level_id), "name": "JSS 3", "ordinal": 3},
            headers=world.auth(world.admin_token),
        )
        assert created.status_code == 201
        r = await world.client.delete(
            f"/api/v1/classes/{created.json()['id']}",
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 204

    async def test_subject_in_use_is_refused_pristine_deletes(self, world) -> None:
        await self._seed_subject_enrolment(world, world.subject_ids[0], world.class_ids[0])
        r = await world.client.delete(
            f"/api/v1/subjects/{world.subject_ids[0]}",
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 409
        assert "enrolled" in r.json()["detail"]

        created = await world.client.post(
            "/api/v1/subjects",
            json={"name": "Civic Edu", "code": None},
            headers=world.auth(world.admin_token),
        )
        assert created.status_code == 201
        r = await world.client.delete(
            f"/api/v1/subjects/{created.json()['id']}",
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 204

    async def test_class_subject_in_use_is_refused_pristine_deletes(self, world) -> None:
        await self._seed_subject_enrolment(world, world.subject_ids[0], world.class_ids[0])
        cs = await world.client.get(
            f"/api/v1/class-subjects?class_id={world.class_ids[0]}",
            headers=world.auth(world.admin_token),
        )
        cs_id = str(cs.json()[0]["subject_id"] and cs.json()[0]["id"])
        r = await world.client.delete(
            f"/api/v1/class-subjects/{cs_id}", headers=world.auth(world.admin_token)
        )
        assert r.status_code == 409
        assert "enrolled" in r.json()["detail"]

        fresh = await world.client.post(
            "/api/v1/class-subjects",
            json={"class_id": str(world.class_ids[1]), "subject_id": str(world.subject_ids[0])},
            headers=world.auth(world.admin_token),
        )
        assert fresh.status_code == 201
        r = await world.client.delete(
            f"/api/v1/class-subjects/{fresh.json()['id']}",
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 204

    async def test_section_offering_subject_is_refused(self, world) -> None:
        # a fresh subject so we can scope it to one section without colliding
        new_sub = await world.client.post(
            "/api/v1/subjects",
            json={"name": "Civic Edu", "code": None},
            headers=world.auth(world.admin_token),
        )
        new_sub_id = new_sub.json()["id"]
        section = await world.client.post(
            "/api/v1/sections",
            json={"class_id": str(world.class_ids[0]), "name": "Arm A"},
            headers=world.auth(world.admin_token),
        )
        sec_id = section.json()["id"]
        offered = await world.client.post(
            "/api/v1/class-subjects",
            json={
                "class_id": str(world.class_ids[0]),
                "subject_id": new_sub_id,
                "section_id": sec_id,
            },
            headers=world.auth(world.admin_token),
        )
        assert offered.status_code == 201
        r = await world.client.delete(
            f"/api/v1/sections/{sec_id}", headers=world.auth(world.admin_token)
        )
        assert r.status_code == 409
        assert "subjects" in r.json()["detail"]

    async def test_bare_section_deletes(self, world) -> None:
        bare = await world.client.post(
            "/api/v1/sections",
            json={"class_id": str(world.class_ids[1]), "name": "Arm B"},
            headers=world.auth(world.admin_token),
        )
        assert bare.status_code == 201
        r = await world.client.delete(
            f"/api/v1/sections/{bare.json()['id']}",
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 204

    async def test_delete_without_manage_is_403(self, world) -> None:
        r = await world.client.delete(
            f"/api/v1/classes/{world.class_ids[0]}",
            headers=world.auth(world.teacher_token),
        )
        assert r.status_code == 403
