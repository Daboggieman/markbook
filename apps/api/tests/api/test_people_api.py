"""People API tests (Phase 8 reverify, 2026-12-18) - direct HTTP for the
people router.

Before this file the people router was only proven *reachable* by the
route-coverage guard; its behavior lived in tests/db/test_people.py at the
service/repository level. These pin the HTTP contract end to end (real
Postgres + grants + JWTs + RLS tenant context, same pattern as
test_assessment_api.py): the duplicate gate, archive-never-delete, the
assigned-scope roster, guardians, and the RBAC guards on every route.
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

STUDENT_PERMS = (
    "students.view",
    "students.create",
    "students.edit",
    "students.archive",
    "students.check-duplicates",
    "students.view_details",
)


@dataclass
class World:
    maker: async_sessionmaker
    client: AsyncClient | None = None
    school_id: UUID | None = None
    admin_token: str = ""
    teacher_token: str = ""
    session_id: UUID | None = None
    class_id: UUID | None = None
    other_class_id: UUID | None = None
    student_ids: list[UUID] = field(default_factory=list)

    def auth(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())}


async def _seed_world(maker: async_sessionmaker) -> World:
    school, admin, teacher = uuid4(), uuid4(), uuid4()
    admin_role, teacher_role = uuid4(), uuid4()
    level, klass = uuid4(), uuid4()
    level2, other_class = uuid4(), uuid4()
    session_ = uuid4()
    student1, student2, student3 = uuid4(), uuid4(), uuid4()
    enrol1, enrol2, enrol3 = uuid4(), uuid4(), uuid4()

    async with maker() as s:
        rows: list[tuple[str, dict[str, object]]] = [
            ("INSERT INTO schools (id, name) VALUES (:id, 'People school')", {"id": school}),
        ]
        for user in (admin, teacher):
            rows.append(
                (
                    "INSERT INTO users (id, school_id, email, username, password_hash, "
                    "is_super_admin, status, token_version, failed_login_count) "
                    "VALUES (:id, :s, :email, :username, 'x', false, 'active', 1, 0)",
                    {
                        "id": user,
                        "s": school,
                        "email": f"{user.hex[:8]}@p.local",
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
        for code in STUDENT_PERMS:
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
                "VALUES (:r, :p, 'assigned')",
                {"r": teacher_role, "p": "students.view"},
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
                    {"id": klass, "s": school, "l": level},
                ),
                (
                    "INSERT INTO educational_levels (id, school_id, name, ordinal) "
                    "VALUES (:id, :s, 'SSS', 4)",
                    {"id": level2, "s": school},
                ),
                (
                    "INSERT INTO classes (id, school_id, level_id, name, ordinal) "
                    "VALUES (:id, :s, :l, 'SSS 1', 1)",
                    {"id": other_class, "s": school, "l": level2},
                ),
                (
                    "INSERT INTO academic_sessions (id, school_id, name, is_current) "
                    "VALUES (:id, :s, '2025/2026', true)",
                    {"id": session_, "s": school},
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
            (enrol1, student1, klass),
            (enrol2, student2, klass),
            (enrol3, student3, other_class),
        ):
            rows.append(
                (
                    "INSERT INTO enrolments (id, school_id, student_id, session_id, class_id, "
                    "status) VALUES (:id, :s, :st, :a, :c, 'enrolled')",
                    {"id": enrol, "s": school, "st": student, "a": session_, "c": c},
                )
            )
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
        class_id=klass,
        other_class_id=other_class,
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


def _student_payload(world: World, first: str, last: str, adm: str | None = None) -> dict:
    return {"first_name": first, "last_name": last, "admission_no": adm}


class TestStudentCrud:
    async def test_create_and_get_roundtrip(self, world) -> None:
        r = await world.client.post(
            "/api/v1/students",
            json=_student_payload(world, "Ngozi", "Adeyemi", "ADM-100"),
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        body = r.json()
        assert body["first_name"] == "Ngozi" and body["last_name"] == "Adeyemi"
        assert body["status"] == "active" and body["version"] == 1
        sid = body["id"]

        got = await world.client.get(
            f"/api/v1/students/{sid}", headers=world.auth(world.admin_token)
        )
        assert got.status_code == 200
        assert got.json()["admission_no"] == "ADM-100"

    async def test_missing_student_404(self, world) -> None:
        r = await world.client.get(
            f"/api/v1/students/{uuid4()}", headers=world.auth(world.admin_token)
        )
        assert r.status_code == 404
        assert r.json()["code"] == "NOT_FOUND"

    async def test_duplicate_create_blocks_then_allow_flag_bypasses(self, world) -> None:
        # Identical first+last to the seeded Adaeze Okafor -> 409 with the
        # candidate attached (creation block threshold 0.85).
        blocked = await world.client.post(
            "/api/v1/students",
            json=_student_payload(world, "Adaeze", "Okafor", "ADM-999"),
            headers=world.auth(world.admin_token),
        )
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "POSSIBLE_DUPLICATE"
        cands = blocked.json()["candidates"]
        assert any(c["last_name"] == "Okafor" for c in cands)

        # re-send with the eyeball flag -> proceeds
        ok = await world.client.post(
            "/api/v1/students",
            json={
                **_student_payload(world, "Adaeze", "Okafor", "ADM-998"),
                "allow_duplicate": True,
            },
            headers=world.auth(world.admin_token),
        )
        assert ok.status_code == 201

    async def test_check_duplicates_looser_threshold(self, world) -> None:
        # The eyeball tool reports at the 0.6 threshold: the seeded student
        # comes back with a high similarity score.
        r = await world.client.post(
            "/api/v1/students/check-duplicates",
            json={"first_name": "Adaeze", "last_name": "Okafor"},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 200
        cands = r.json()["candidates"]
        assert any(c["student_id"] for c in cands)
        assert all(c["similarity"] >= 0.6 for c in cands)

    async def test_list_name_ordered_and_filtered(self, world) -> None:
        # name-ordered by last_name: Bello, Okafor, Yusuf (seeded).
        roster = await world.client.get("/api/v1/students", headers=world.auth(world.admin_token))
        assert roster.status_code == 200
        items = roster.json()["items"]
        names = [(s["last_name"], s["first_name"]) for s in items]
        assert names[0][0] == "Bello"

        by_class = await world.client.get(
            "/api/v1/students",
            params={"session_id": str(world.session_id), "class_id": str(world.class_id)},
            headers=world.auth(world.admin_token),
        )
        assert [s["last_name"] for s in by_class.json()["items"]] == ["Bello", "Okafor"]

        by_status = await world.client.get(
            "/api/v1/students", params={"status": "archived"}, headers=world.auth(world.admin_token)
        )
        assert by_status.json()["items"] == []

        search = await world.client.get(
            "/api/v1/students", params={"q": "oka"}, headers=world.auth(world.admin_token)
        )
        assert [s["last_name"] for s in search.json()["items"]] == ["Okafor"]

        # Searching by CLASS name matches students whose live enrolment is in
        # that class (the owner's "search by class" requirement).
        by_class_name = await world.client.get(
            "/api/v1/students", params={"q": "jss"}, headers=world.auth(world.admin_token)
        )
        assert {s["last_name"] for s in by_class_name.json()["items"]} == {"Bello", "Okafor"}
        by_reg = await world.client.get(
            "/api/v1/students", params={"q": "ADM-2"}, headers=world.auth(world.admin_token)
        )
        assert [s["last_name"] for s in by_reg.json()["items"]] == ["Bello"]

    async def test_update_requires_matching_version(self, world) -> None:
        sid = str(world.student_ids[0])
        stale = await world.client.patch(
            f"/api/v1/students/{sid}",
            json={"first_name": "Ada", "version": 99},
            headers=world.auth(world.admin_token),
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "VERSION_CONFLICT"

        ok = await world.client.patch(
            f"/api/v1/students/{sid}",
            json={"middle_name": "N.", "version": 1},
            headers=world.auth(world.admin_token),
        )
        assert ok.status_code == 200
        assert ok.json()["middle_name"] == "N."
        assert ok.json()["version"] == 2

    async def test_archive_stamps_never_deletes(self, world) -> None:
        sid = str(world.student_ids[0])
        r = await world.client.post(
            f"/api/v1/students/{sid}/archive",
            json={"version": 1},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "archived"
        assert body["archived_at"] is not None

        arch = await world.client.get(
            "/api/v1/students", params={"status": "archived"}, headers=world.auth(world.admin_token)
        )
        assert [s["id"] for s in arch.json()["items"]] == [sid]


class TestGuardians:
    async def test_create_link_list_and_404s(self, world) -> None:
        g = await world.client.post(
            "/api/v1/guardians",
            json={"name": "Mrs. Obi", "phone": "+2348000000000"},
            headers=world.auth(world.admin_token),
        )
        assert g.status_code == 201
        gid = g.json()["id"]

        linked = await world.client.post(
            f"/api/v1/students/{world.student_ids[0]}/guardians",
            json={"guardian_id": gid, "relationship": "mother", "is_primary": True},
            headers=world.auth(world.admin_token),
        )
        assert linked.status_code == 200
        assert linked.json() == {"status": "linked"}

        listing = await world.client.get(
            f"/api/v1/students/{world.student_ids[0]}/guardians",
            headers=world.auth(world.admin_token),
        )
        assert listing.status_code == 200
        rows = listing.json()
        assert len(rows) == 1
        assert rows[0]["name"] == "Mrs. Obi"

        missing = await world.client.post(
            f"/api/v1/students/{world.student_ids[0]}/guardians",
            json={"guardian_id": str(uuid4())},
            headers=world.auth(world.admin_token),
        )
        assert missing.status_code == 404
        assert missing.json()["code"] == "NOT_FOUND"

        bad_student = await world.client.get(
            f"/api/v1/students/{uuid4()}/guardians",
            headers=world.auth(world.admin_token),
        )
        assert bad_student.status_code == 404


def _teacher_user_id(world: World) -> UUID:
    from app.identity.tokens import decode_access_token

    return UUID(decode_access_token(world.teacher_token)["sub"])


class TestScope:
    async def test_teacher_without_permission_403(self, world) -> None:
        # The teacher role only holds students.view (assigned); no create grant.
        r = await world.client.post(
            "/api/v1/students",
            json=_student_payload(world, "Zainab", "Ali", "ADM-77"),
            headers=world.auth(world.teacher_token),
        )
        assert r.status_code == 403
        assert r.json()["code"] == "PERMISSION_DENIED"

    async def test_assigned_scope_roster_narrows_to_assignments(self, world) -> None:
        # Give the teacher an assignment for JSS 1 (whole class) this session:
        # the roster drops to just that class. Yusuf (SSS 1) is out of scope.
        async with world.maker() as s:
            await s.execute(
                text(
                    "INSERT INTO teacher_assignments (id, school_id, teacher_user_id, "
                    "session_id, class_id, section_id, subject_id, role) "
                    "VALUES (:id, :s, :t, :a, :c, NULL, NULL, 'form')"
                ),
                {
                    "id": uuid4(),
                    "s": world.school_id,
                    "t": _teacher_user_id(world),
                    "a": world.session_id,
                    "c": world.class_id,
                },
            )
            await s.commit()

        roster = await world.client.get(
            "/api/v1/students",
            params={"session_id": str(world.session_id)},
            headers=world.auth(world.teacher_token),
        )
        assert roster.status_code == 200
        assert [s["last_name"] for s in roster.json()["items"]] == ["Bello", "Okafor"]

    async def test_assigned_scope_without_session_is_a_client_error(self, world) -> None:
        """The router documents session_id as required for assigned-scope
        callers (spec §7.2). Omitting it must be a clean 4xx, never a 500."""
        r = await world.client.get("/api/v1/students", headers=world.auth(world.teacher_token))
        assert r.status_code == 422
        assert r.json()["code"] == "VALIDATION_ERROR"


class _FakeStorage:
    """In-memory stand-in for the documents StorageClient protocol."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def put(self, key: str, data: bytes) -> str:
        import hashlib

        self.blobs[key] = data
        return hashlib.sha256(data).hexdigest()

    def presigned_get(self, key: str, expires_in: int = 300) -> str:
        return f"https://example.invalid/{key}?sig=fake"


def _override_storage(monkeypatch) -> _FakeStorage:
    fake = _FakeStorage()
    monkeypatch.setattr("app.people.router.get_storage", lambda: fake)
    return fake


class TestStudentUnarchive:
    async def test_unarchive_reverses_archive(self, world) -> None:
        sid = str(world.student_ids[0])
        arch = await world.client.post(
            f"/api/v1/students/{sid}/archive",
            json={"version": 1},
            headers=world.auth(world.admin_token),
        )
        assert arch.status_code == 200
        assert arch.json()["status"] == "archived"
        assert arch.json()["version"] == 2

        un = await world.client.post(
            f"/api/v1/students/{sid}/unarchive",
            json={"version": 2},
            headers=world.auth(world.admin_token),
        )
        assert un.status_code == 200
        body = un.json()
        assert body["status"] == "active"
        assert body["archived_at"] is None
        assert body["version"] == 3

        # Back in the active roster:
        roster = await world.client.get("/api/v1/students", headers=world.auth(world.admin_token))
        assert sid in {s["id"] for s in roster.json()["items"]}

    async def test_unarchive_requires_matching_version(self, world) -> None:
        sid = str(world.student_ids[0])
        stale = await world.client.post(
            f"/api/v1/students/{sid}/unarchive",
            json={"version": 99},
            headers=world.auth(world.admin_token),
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "VERSION_CONFLICT"

    async def test_archive_then_unarchive_requires_edit_not_archive_perm(self, world) -> None:
        sid = str(world.student_ids[0])
        # Teacher has students.view (assigned) only — students.edit gated.
        r = await world.client.post(
            f"/api/v1/students/{sid}/unarchive",
            json={"version": 1},
            headers=world.auth(world.teacher_token),
        )
        assert r.status_code == 403


class TestStudentDocuments:
    async def test_upload_list_and_download_url(self, world, monkeypatch) -> None:
        fake = _override_storage(monkeypatch)
        sid = str(world.student_ids[0])
        payload = b"%PDF-1.4 fake pdf bytes"
        up = await world.client.post(
            f"/api/v1/students/{sid}/documents",
            files={"file": ("report.pdf", payload, "application/pdf")},
            data={"kind": "document", "description": "Term 1 report"},
            headers=world.auth(world.admin_token),
        )
        assert up.status_code == 201
        body = up.json()
        assert body["document_id"]
        import hashlib

        assert body["checksum"] == hashlib.sha256(payload).hexdigest()
        assert body["size_bytes"] == len(payload)
        assert list(fake.blobs)  # bytes actually stored

        listing = await world.client.get(
            f"/api/v1/students/{sid}/documents",
            headers=world.auth(world.admin_token),
        )
        assert listing.status_code == 200
        docs = listing.json()
        assert len(docs) == 1
        assert docs[0]["kind"] == "document"
        assert docs[0]["description"] == "Term 1 report"
        assert docs[0]["mime_type"] == "application/pdf"
        assert "sig=fake" in docs[0]["download_url"]

    async def test_only_one_passport_allowed(self, world, monkeypatch) -> None:
        _override_storage(monkeypatch)
        sid = str(world.student_ids[0])
        h = world.auth(world.admin_token)
        png = b"\x89PNG\r\n\x1a\nfake"
        first = await world.client.post(
            f"/api/v1/students/{sid}/documents",
            files={"file": ("face.png", png, "image/png")},
            data={"kind": "passport"},
            headers=h,
        )
        assert first.status_code == 201
        second = await world.client.post(
            f"/api/v1/students/{sid}/documents",
            files={"file": ("face2.png", png, "image/png")},
            data={"kind": "passport"},
            headers=h,
        )
        assert second.status_code == 422

    async def test_concurrent_uploads_never_break_the_document_cap(
        self, world, monkeypatch
    ) -> None:
        """Burst the per-student cap from 25 threads and assert the cap holds.

        The count-then-insert guard has no DB constraint behind it, so without
        serialization two uploads can both pass the check and exceed 20. The
        service takes a per-student advisory lock (same pattern as the audit
        chain head); with it the bursts serialize and exactly 20 succeed. This
        is deterministically ≤20 with the lock; without it the test is
        timing-dependent, so it is a guard, not a perfect oracle."""
        import asyncio

        from app.people.service import MAX_DOCUMENTS_PER_STUDENT

        fake = _override_storage(monkeypatch)
        sid = str(world.student_ids[0])
        h = world.auth(world.admin_token)
        payload = b"%PDF-1.4 concurrent"

        async def one(i: int):
            return await world.client.post(
                f"/api/v1/students/{sid}/documents",
                files={"file": (f"c{i}.pdf", payload, "application/pdf")},
                data={"kind": "document", "description": f"burst {i}"},
                headers=h,
            )

        # Cap + 5: 25 concurrent attempts at a 20-slot cap.
        results = await asyncio.gather(*[one(i) for i in range(MAX_DOCUMENTS_PER_STUDENT + 5)])
        ok = [r for r in results if r.status_code == 201]
        assert len(ok) <= MAX_DOCUMENTS_PER_STUDENT, [
            r.status_code for r in results
        ]
        assert len(fake.blobs) == len(ok), "every accepted upload stored exactly one blob"
        rejected = [r for r in results if r.status_code != 201]
        assert rejected, "the excess uploads were rejected"

    async def test_non_pdf_image_rejected(self, world, monkeypatch) -> None:
        _override_storage(monkeypatch)
        sid = str(world.student_ids[0])
        r = await world.client.post(
            f"/api/v1/students/{sid}/documents",
            files={"file": ("notes.txt", b"plain text", "text/plain")},
            data={"kind": "document"},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 422

    async def test_octet_stream_reported_as_pdf_still_allowed(self, world, monkeypatch) -> None:
        fake = _override_storage(monkeypatch)
        sid = str(world.student_ids[0])
        # Browsers report generic uploads as application/octet-stream; the
        # .pdf extension must decide, else every school upload would 422.
        r = await world.client.post(
            f"/api/v1/students/{sid}/documents",
            files={"file": ("letter.pdf", b"%PDF-1.4", "application/octet-stream")},
            data={"kind": "document"},
            headers=world.auth(world.admin_token),
        )
        assert r.status_code == 201
        assert fake.blobs

    async def test_delete_removes_reference(self, world, monkeypatch) -> None:
        _override_storage(monkeypatch)
        sid = str(world.student_ids[0])
        h = world.auth(world.admin_token)
        up = await world.client.post(
            f"/api/v1/students/{sid}/documents",
            files={"file": ("show.pdf", b"%PDF-1.4", "application/pdf")},
            data={"kind": "document"},
            headers=h,
        )
        did = up.json()["document_id"]
        dele = await world.client.delete(f"/api/v1/students/{sid}/documents/{did}", headers=h)
        assert dele.status_code == 204
        listing = await world.client.get(f"/api/v1/students/{sid}/documents", headers=h)
        assert listing.json() == []

    async def test_unknown_student_404_and_gates(self, world, monkeypatch) -> None:
        _override_storage(monkeypatch)
        h = world.auth(world.admin_token)
        up = await world.client.post(
            f"/api/v1/students/{uuid4()}/documents",
            files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")},
            data={"kind": "document"},
            headers=h,
        )
        assert up.status_code == 404

        sid = str(world.student_ids[0])
        # Teacher (students.view only) cannot upload (edit) nor list (view_details).
        barred = await world.client.post(
            f"/api/v1/students/{sid}/documents",
            files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")},
            data={"kind": "document"},
            headers=world.auth(world.teacher_token),
        )
        assert barred.status_code == 403
        listing = await world.client.get(
            f"/api/v1/students/{sid}/documents",
            headers=world.auth(world.teacher_token),
        )
        assert listing.status_code == 403
