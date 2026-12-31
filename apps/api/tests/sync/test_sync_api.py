"""Phase 7 API tests — the offline sync protocol over real HTTP (spec §11, §14).

Proven end to end:

  - device registration returns the per-device key exactly once;
  - an op applies (score_changes with source desktop_sync + audit), a re-push
    of the same idempotency_key replays the stored result with status
    `duplicate` and never re-applies (duplicate prevention, §14);
  - a stale base_version answers `conflict` with the server's current value
    and version — never overwritten (§11.3 step 6, §11.4);
  - a locked assessment answers `rejected` (§11.3 step 4);
  - a revoked device (and a push with no device at all) is rejected — the
    client wipes local data on this response (§11.1 step 4);
  - the bootstrap returns the ASSIGNED assessments in EDITABLE states only
    (§11.1 step 2) — published assessments never cached;
  - the pull walks the (updated_at, id) cursor and stops re-serving rows.

The sync module calls other modules through their service interfaces only;
these tests therefore also exercise the Phase 5/3 seams from a new caller.
"""

# ruff: noqa: S608  — fixed literal SQL seeding against the testcontainer owner.

import json
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.identity.service import hash_password
from app.identity.tokens import create_access_token
from app.platform import db as platform_db

pytestmark = pytest.mark.db

PASSWORD = "Correct-Horse-9"

TEMPLATE = {
    "components": [
        {"key": "CA1", "label": "First CA", "max_score": "10.00", "weight": "10", "required": True},
        {"key": "Exam", "label": "Exam", "max_score": "60.00", "weight": "60", "required": True},
    ]
}

STUDENTS = ("ada", "bayo")

TEACHER_PERMS = ("assessments.view", "scores.enter", "scores.view", "scores.submit")
ADMIN_PERMS = ("assessments.view", "assessments.manage", "scores.enter", "scores.view")


@dataclass
class World:
    maker: async_sessionmaker
    client: AsyncClient | None = None
    school_id: UUID = field(default_factory=uuid4)
    users: dict = field(default_factory=dict)  # name → (user_id, token)
    template_id: UUID = field(default_factory=uuid4)
    version_id: UUID = field(default_factory=uuid4)
    session_id: UUID = field(default_factory=uuid4)
    term_id: UUID = field(default_factory=uuid4)
    class_id: UUID = field(default_factory=uuid4)
    subject_id: UUID = field(default_factory=uuid4)
    class_subject_id: UUID = field(default_factory=uuid4)
    # a SECOND subject (also assigned to the teacher) so the seed can hold one
    # DRAFT assessment (sync-cacheable) and one PUBLISHED one — the unique
    # (school, term, class, subject, section) key forbids two on one subject
    subject2_id: UUID = field(default_factory=uuid4)
    class_subject2_id: UUID = field(default_factory=uuid4)
    assessment_id: UUID = field(default_factory=uuid4)
    published_assessment_id: UUID = field(default_factory=uuid4)
    se_ids: dict = field(default_factory=dict)  # student name → subject_enrolment_id
    device_id: UUID | None = None
    device_key: str | None = None

    def auth(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid4())}

    def token(self, who: str) -> str:
        return self.users[who][1]

    def uid(self, who: str) -> UUID:
        return self.users[who][0]

    def device_header(self) -> dict[str, str]:
        return {"X-Device-Id": str(self.device_id)} if self.device_id else {}


async def _seed_world(maker: async_sessionmaker) -> World:
    w = World(maker=maker)
    user_ids = {who: uuid4() for who in ("teacher", "admin")}
    w.users = {who: (uid, "") for who, uid in user_ids.items()}
    ids = {name: uuid4() for name in STUDENTS}
    enrols = {name: uuid4() for name in STUDENTS}
    w.se_ids = {name: uuid4() for name in STUDENTS}
    role_ids = {name: uuid4() for name in ("Teacher", "Admin")}
    pw_hash = hash_password(PASSWORD)

    stmts: list[tuple[str, dict]] = [
        ("INSERT INTO schools (id, name) VALUES (:id, 'Phase 7 Sync')", {"id": w.school_id}),
        *[
            (
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :s, :email, :username, :pw, false, 'active', 1, 0)",
                {
                    "id": uid,
                    "s": w.school_id,
                    "email": f"{who}@phase7.local",
                    "username": f"u_{who}",
                    "pw": pw_hash,
                },
            )
            for who, uid in user_ids.items()
        ],
        *[
            (
                "INSERT INTO roles (id, school_id, name) VALUES (:id, :s, :n)",
                {"id": rid, "s": w.school_id, "n": name},
            )
            for name, rid in role_ids.items()
        ],
        *[
            (
                "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
                "VALUES (:r, :p, :sc)",
                {"r": role_ids[role], "p": perm, "sc": scope},
            )
            for role, perms in {
                "Admin": ADMIN_PERMS,
                "Teacher": TEACHER_PERMS,
            }.items()
            for perm in perms
            for scope in (["assigned"] if role == "Teacher" else ["school"])
        ],
        *[
            (
                "INSERT INTO user_roles (user_id, role_id, school_id) VALUES (:u, :r, :s)",
                {"u": w.uid(role.lower()), "r": rid, "s": w.school_id},
            )
            for role, rid in role_ids.items()
        ],
        (
            "INSERT INTO educational_levels (id, school_id, name, ordinal) "
            "VALUES (:id, :s, 'JSS', 2)",
            {"id": uuid4(), "s": w.school_id},
        ),
        (
            "INSERT INTO classes (id, school_id, level_id, name, ordinal) "
            "SELECT :id, :s, id, 'JSS 1', 1 FROM educational_levels WHERE school_id = :s",
            {"id": w.class_id, "s": w.school_id},
        ),
        (
            "INSERT INTO subjects (id, school_id, name) VALUES (:id, :s, 'Mathematics')",
            {"id": w.subject_id, "s": w.school_id},
        ),
        (
            "INSERT INTO class_subjects (id, school_id, class_id, subject_id) "
            "VALUES (:id, :s, :c, :sub)",
            {"id": w.class_subject_id, "s": w.school_id, "c": w.class_id, "sub": w.subject_id},
        ),
        (
            "INSERT INTO subjects (id, school_id, name) VALUES (:id, :s, 'English')",
            {"id": w.subject2_id, "s": w.school_id},
        ),
        (
            "INSERT INTO class_subjects (id, school_id, class_id, subject_id) "
            "VALUES (:id, :s, :c, :sub)",
            {"id": w.class_subject2_id, "s": w.school_id, "c": w.class_id, "sub": w.subject2_id},
        ),
        (
            "INSERT INTO academic_sessions (id, school_id, name, is_current) "
            "VALUES (:id, :s, '2025/2026', true)",
            {"id": w.session_id, "s": w.school_id},
        ),
        (
            "INSERT INTO terms (id, school_id, session_id, name, ordinal) "
            "VALUES (:id, :s, :a, 'First Term', 1)",
            {"id": w.term_id, "s": w.school_id, "a": w.session_id},
        ),
        (
            "INSERT INTO assessment_templates (id, school_id, name) VALUES (:id, :s, 'Default')",
            {"id": w.template_id, "s": w.school_id},
        ),
        (
            "INSERT INTO assessment_template_versions "
            "(id, school_id, template_id, version_no, status, definition) "
            "VALUES (:id, :s, :t, 1, 'active', :def)",
            {"id": w.version_id, "s": w.school_id, "t": w.template_id, "def": json.dumps(TEMPLATE)},
        ),
    ]

    async with maker() as s:
        for stmt, params in stmts:
            await s.execute(text(stmt), params)
        for stmt, params in (
            [
                (
                    "INSERT INTO students (id, school_id, first_name, last_name, "
                    "admission_no, status) "
                    "VALUES (:id, :s, :fn, 'Sync', :adm, 'active')",
                    {"id": ids[n], "s": w.school_id, "fn": n.capitalize(), "adm": f"SYN-{i}"},
                )
                for i, n in enumerate(STUDENTS, start=1)
            ]
            + [
                (
                    "INSERT INTO enrolments (id, school_id, student_id, session_id, "
                    "class_id, status) "
                    "VALUES (:id, :s, :st, :a, :c, 'enrolled')",
                    {
                        "id": enrols[n],
                        "s": w.school_id,
                        "st": ids[n],
                        "a": w.session_id,
                        "c": w.class_id,
                    },
                )
                for n in STUDENTS
            ]
            + [
                (
                    "INSERT INTO subject_enrolments (id, school_id, enrolment_id, "
                    "class_subject_id) "
                    "VALUES (:id, :s, :e, :cs)",
                    {"id": w.se_ids[n], "s": w.school_id, "e": enrols[n], "cs": w.class_subject_id},
                )
                for n in STUDENTS
            ]
            + [
                (
                    "INSERT INTO teacher_assignments (id, school_id, teacher_user_id, "
                    "session_id, class_id, section_id, subject_id, role) "
                    "VALUES (:id, :s, :t, :a, :c, NULL, :sub, 'subject')",
                    {
                        "id": uuid4(),
                        "s": w.school_id,
                        "t": w.uid("teacher"),
                        "a": w.session_id,
                        "c": w.class_id,
                        "sub": w.subject_id,
                    },
                ),
                # the second subject is also assigned — the published
                # assessment on it tests the bootstrap's editable-state filter
                (
                    "INSERT INTO teacher_assignments (id, school_id, teacher_user_id, "
                    "session_id, class_id, section_id, subject_id, role) "
                    "VALUES (:id, :s, :t, :a, :c, NULL, :sub2, 'subject')",
                    {
                        "id": uuid4(),
                        "s": w.school_id,
                        "t": w.uid("teacher"),
                        "a": w.session_id,
                        "c": w.class_id,
                        "sub2": w.subject2_id,
                    },
                ),
            ]
        ):
            await s.execute(text(stmt), params)
        await s.commit()

    w.assessment_id = await _add_assessment(w, w.term_id, "draft")
    w.published_assessment_id = await _add_assessment(w, w.term_id, "published", w.subject2_id)

    for who, uid in user_ids.items():
        token, _ = create_access_token(
            user_id=uid, school_id=w.school_id, token_version=1, session_id=uuid4()
        )
        w.users[who] = (uid, token)
    return w


async def _add_assessment(
    w: World, term_id: UUID, state: str, subject_id: UUID | None = None
) -> UUID:
    assessment = uuid4()
    async with w.maker() as s:
        await s.execute(
            text(
                "INSERT INTO assessments (id, school_id, term_id, class_id, section_id, "
                "subject_id, template_version_id, workflow_state) "
                "VALUES (:id, :s, :t, :c, NULL, :sub, :v, :st)"
            ),
            {
                "id": assessment,
                "s": w.school_id,
                "t": term_id,
                "c": w.class_id,
                "sub": subject_id or w.subject_id,
                "v": w.version_id,
                "st": state,
            },
        )
        await s.commit()
    return assessment


async def _register_device(w: World, who: str = "teacher") -> None:
    r = await w.client.post(
        "/api/v1/sync/devices/register",
        json={"label": "Test Laptop", "platform": "linux"},
        headers=w.auth(w.token(who)),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    w.device_id = UUID(body["device_id"])
    w.device_key = body["device_key"]


def _op(w: World, **over) -> dict:
    base = {
        "idempotency_key": str(uuid4()),
        "op_type": "score.upsert",
        "assessment_id": str(w.assessment_id),
        "subject_enrolment_id": str(w.se_ids["ada"]),
        "component_key": "CA1",
        "status": "entered",
        "value": "8.00",
        "base_version": None,
        "client_time": "2026-12-02T09:15:00Z",
    }
    base.update(over)
    return base


async def _push(w: World, ops: list[dict], *, who: str = "teacher") -> dict:
    r = await w.client.post(
        "/api/v1/sync/push",
        json={"ops": ops},
        headers={**w.auth(w.token(who)), **w.device_header()},
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
async def world(migrated_url: str, monkeypatch):
    """App wired at the testcontainer DB + one seeded school + a device."""
    engine = create_async_engine(migrated_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    from app.main import create_app

    w = await _seed_world(maker)
    app = create_app()
    w.client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    async with w.client:
        await _register_device(w)
        yield w
    await engine.dispose()


# ---- device lifecycle (§11.1) -------------------------------------------------


class TestDeviceLifecycle:
    async def test_register_returns_key_once(self, world) -> None:
        w = world
        r = await w.client.post(
            "/api/v1/sync/devices/register",
            json={"label": "Second Device", "platform": "linux"},
            headers=w.auth(w.token("teacher")),
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert len(body["device_key"]) == 64  # 32 bytes hex
        async with w.maker() as s:
            row = (
                await s.execute(
                    text("SELECT revoked_at, device_key IS NOT NULL FROM devices WHERE id = :d"),
                    {"d": UUID(body["device_id"])},
                )
            ).one()
        assert row[0] is None and row[1] is True

        # the device list shows both, no key material
        r = await w.client.get("/api/v1/sync/devices", headers=w.auth(w.token("teacher")))
        assert r.status_code == 200
        devices = r.json()["items"]
        assert len(devices) == 2
        assert all("device_key" not in d for d in devices)

    async def test_revoke_own_device(self, world) -> None:
        w = world
        r = await w.client.post(
            f"/api/v1/sync/devices/{w.device_id}/revoke",
            headers=w.auth(w.token("teacher")),
        )
        assert r.status_code == 200, r.text
        row = await _scalar(
            w, "SELECT revoked_at IS NOT NULL FROM devices WHERE id = :d", {"d": w.device_id}
        )
        assert row is True

    async def test_cannot_revoke_foreign_user_device(self, world) -> None:
        w = world
        r = await w.client.post(
            f"/api/v1/sync/devices/{w.device_id}/revoke",
            headers=w.auth(w.token("admin")),
        )
        assert r.status_code == 404, r.text


# ---- push pipeline (§11.3, §14) ------------------------------------------------


class TestPush:
    async def test_applies_and_replays_duplicate(self, world) -> None:
        w = world
        op = _op(w)
        body = await _push(w, [op])
        [first] = body["results"]
        assert first["status"] == "applied", first
        assert first["new_version"] == 1

        # retry after timeout: the SAME idempotency_key replays, never re-applies
        body = await _push(w, [op])
        [again] = body["results"]
        assert again["status"] == "duplicate"
        assert again["new_version"] == 1
        version = await _scalar(
            w,
            "SELECT version FROM scores WHERE assessment_id = :a AND component_key = 'CA1'",
            {"a": w.assessment_id},
        )
        assert version == 1  # no second apply

        # the ledger row carries source-traceable shape
        ledger = await _rows(
            w,
            "SELECT status, op_type FROM sync_operations WHERE idempotency_key = :k",
            {"k": op["idempotency_key"]},
        )
        assert len(ledger) == 1 and ledger[0][0] == "applied"

    async def test_applied_op_writes_desktop_sync_ledger(self, world) -> None:
        w = world
        await _push(w, [_op(w)])
        row = await _scalar(
            w,
            "SELECT source FROM score_changes ORDER BY changed_at DESC LIMIT 1",
            {},
        )
        assert row == "desktop_sync"

    async def test_conflict_returns_server_state_never_overwrites(self, world) -> None:
        w = world
        await _push(w, [_op(w, value="8.00")])  # v1: 8.00
        stale = _op(w, value="9.50", base_version=0)  # stale: thinks v0
        body = await _push(w, [stale])
        [res] = body["results"]
        assert res["status"] == "conflict", res
        assert res["server_value"] == "8.00" and res["server_version"] == 1
        value = await _scalar(
            w,
            "SELECT value FROM scores WHERE assessment_id = :a AND component_key = 'CA1'",
            {"a": w.assessment_id},
        )
        assert Decimal(str(value)) == Decimal("8.00")  # never overwritten

    async def test_rejected_when_assessment_locked(self, world) -> None:
        w = world
        # fill every required cell first — submit's completeness guard
        # refuses an assessment with unresolved components
        await _push(
            w,
            [
                _op(w, value="8.00", component_key="CA1"),
                _op(w, value="48.00", component_key="Exam"),
                _op(
                    w,
                    subject_enrolment_id=str(w.se_ids["bayo"]),
                    value="6.00",
                    component_key="CA1",
                ),
                _op(
                    w,
                    subject_enrolment_id=str(w.se_ids["bayo"]),
                    value="40.00",
                    component_key="Exam",
                ),
            ],
        )
        r = await w.client.post(
            f"/api/v1/assessments/{w.assessment_id}/submit",
            json={},
            headers=w.auth(w.token("teacher")),
        )
        assert r.status_code == 200, r.text
        body = await _push(w, [_op(w, value="9.00")])
        [res] = body["results"]
        assert res["status"] == "rejected", res
        assert "submitted" in (res["detail"] or "")

    async def test_rejected_for_revoked_device(self, world) -> None:
        w = world
        r = await w.client.post(
            f"/api/v1/sync/devices/{w.device_id}/revoke",
            headers=w.auth(w.token("teacher")),
        )
        assert r.status_code == 200
        body = await _push(w, [_op(w)])
        [res] = body["results"]
        assert res["status"] == "rejected"
        assert res["detail"] == "DEVICE_REVOKED"

    async def test_rejected_without_device(self, world) -> None:
        w = world
        r = await w.client.post(
            "/api/v1/sync/push",
            json={"ops": [_op(w)]},
            headers=w.auth(w.token("teacher")),  # no X-Device-Id
        )
        assert r.status_code == 200
        [res] = r.json()["results"]
        assert res["status"] == "rejected"
        assert "device" in (res["detail"] or "").lower()

    async def test_rejected_for_unassigned_assessment(self, world) -> None:
        w = world
        # the teacher's assignment covers their class's subject only; an op
        # against a foreign assessment id cannot be in scope
        body = await _push(w, [_op(w, assessment_id=str(uuid4()))])
        [res] = body["results"]
        assert res["status"] == "rejected", res

    async def test_mixed_batch_settles_each_op_independently(self, world) -> None:
        w = world
        good = _op(w)
        stale = _op(w, value="9.00", base_version=0)
        body = await _push(w, [good, stale])
        r1, r2 = body["results"]
        assert r1["status"] == "applied" and r2["status"] == "conflict"

    async def test_non_numeric_value_settles_rejected_not_500(self, world) -> None:
        """A client-sent malformed value must settle the ONE op as `rejected`
        (§11.3 per-op contract) — never blow up the whole batch as a 500."""
        w = world
        bad = _op(w, value="not-a-number")
        good = _op(w, value="7.00")
        body = await _push(w, [bad, good])
        by_key = {r["idempotency_key"]: r for r in body["results"]}
        assert by_key[bad["idempotency_key"]]["status"] == "rejected"
        assert by_key[good["idempotency_key"]]["status"] == "applied"


# ---- bootstrap and pull (§11.1, §11.5, §14) --------------------------------------


class TestBootstrapAndPull:
    async def test_bootstrap_returns_assigned_editable_only(self, world) -> None:
        w = world
        r = await w.client.get(
            "/api/v1/sync/bootstrap",
            headers={**w.auth(w.token("teacher")), **w.device_header()},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        ids = [a["assessment_id"] for a in body["assessments"]]
        assert str(w.assessment_id) in ids
        assert str(w.published_assessment_id) not in ids  # published → never cached
        [ass] = [a for a in body["assessments"] if a["assessment_id"] == str(w.assessment_id)]
        assert [c["key"] for c in ass["template_definition"]["components"]] == ["CA1", "Exam"]
        assert len(ass["rows"]) == 2  # the roster

    async def test_pull_walks_cursor_and_stops_reserving(self, world) -> None:
        w = world
        await _push(w, [_op(w, value="7.00")])
        r = await w.client.get(
            "/api/v1/sync/pull?since=",
            headers={**w.auth(w.token("teacher")), **w.device_header()},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["scores"]) == 1
        [score] = body["scores"]
        assert score["component_key"] == "CA1" and score["version"] == 1
        assert body["cursor"] != body["since"]

        # the cursor advances: a second pull serves nothing new
        r = await w.client.get(
            f"/api/v1/sync/pull?since={body['cursor']}",
            headers={**w.auth(w.token("teacher")), **w.device_header()},
        )
        assert r.status_code == 200
        assert r.json()["scores"] == []

    async def test_pull_serves_new_changes_after_cursor(self, world) -> None:
        w = world
        r = await w.client.get(
            "/api/v1/sync/pull?since=",
            headers={**w.auth(w.token("teacher")), **w.device_header()},
        )
        assert r.status_code == 200
        cursor = r.json()["cursor"]

        # two fresh ops (distinct keys) → two new score rows
        await _push(
            w,
            [
                _op(w, value="6.00", component_key="CA1"),
                _op(w, value="5.00", component_key="Exam"),
            ],
        )
        r = await w.client.get(
            f"/api/v1/sync/pull?since={cursor}",
            headers={**w.auth(w.token("teacher")), **w.device_header()},
        )
        assert r.status_code == 200
        assert len(r.json()["scores"]) == 2


# ---- raw helpers -----------------------------------------------------------------


async def _scalar(w: World, sql: str, params: dict):
    async with w.maker() as s:
        return await s.scalar(text(sql), params)


async def _rows(w: World, sql: str, params: dict) -> list:
    async with w.maker() as s:
        return (await s.execute(text(sql), params)).fetchall()
