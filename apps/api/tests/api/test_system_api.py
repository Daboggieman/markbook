"""Universal system API (owner brief 2026-12-29, item 2) — the governing console.

The realm is tenant-free: the operator (an `is_super_admin` user in some one
school) reads EVERY school's alerts, registers schools, approves the FIRST
device of a school that has no local device manager yet, and posts
notifications/update alerts. Everything is gated by the app-layer
`require_system_admin` — a non-super user gets 403, a missing bearer 401.

Pins:
  - alerts cross schools (a school-B alert is visible from the A console);
  - system-wide alerts (school_id NULL) are visible too;
  - `approve-first` flips only ANOTHER school's PENDING device, and refuses
    (404) anything already approved;
  - registering a school adds a registry row;
  - a posted notice appears in the feed.
"""
# ruff: noqa: S608  - fixed literal SQL seeding against the test DB owner.

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.identity.tokens import create_access_token
from app.platform import db as platform_db

pytestmark = pytest.mark.db

DEVICE_COLUMNS = "id, user_id, school_id, label, platform, identity, revoked_at, pending_approval"


@dataclass
class World:
    client: AsyncClient | None = None
    url: str = ""
    token_op: str = ""
    token_staff: str = ""
    school_a: object = None
    school_b: object = None
    device_b_pending: object = None
    device_b_active: object = None
    alert_a: object = None
    alert_b: object = None
    alert_w: object = None


async def _seed_world(maker: async_sessionmaker) -> World:
    school_a, school_b, op_a, staff_b = uuid4(), uuid4(), uuid4(), uuid4()
    device_pending, device_active = uuid4(), uuid4()
    alert_a, alert_b, alert_w = uuid4(), uuid4(), uuid4()

    async with maker() as s:
        await s.execute(
            text("INSERT INTO schools (id, name) VALUES (:a, 'Op School'), (:b, 'Staff School')"),
            {"a": school_a, "b": school_b},
        )
        for user_id, school_id, email, super_admin in (
            (op_a, school_a, "op@markbook.local", True),
            (staff_b, school_b, "staff@markbook.local", False),
        ):
            await s.execute(
                text(
                    "INSERT INTO users (id, school_id, email, username, password_hash, "
                    "is_super_admin, status, token_version, failed_login_count, full_name) "
                    "VALUES (:id, :s, :email, :username, 'x', :sa, 'active', 1, 0, :fn)"
                ),
                {
                    "id": user_id,
                    "s": school_id,
                    "email": email,
                    "username": email.split("@")[0],
                    "sa": super_admin,
                    "fn": email.split("@")[0],
                },
            )
        # School B's first browser (pending) + an approved browser.
        await s.execute(
            text(
                f"INSERT INTO devices ({DEVICE_COLUMNS}) VALUES "
                "(:id, :u, :s, 'B bootstrap browser', 'web', 'fp-b-pending', NULL, true)"
            ),
            {"id": device_pending, "u": staff_b, "s": school_b},
        )
        await s.execute(
            text(
                f"INSERT INTO devices ({DEVICE_COLUMNS}) VALUES "
                "(:id, :u, :s, 'B active browser', 'web', 'fp-b-active', NULL, false)"
            ),
            {"id": device_active, "u": staff_b, "s": school_b},
        )
        # Three alerts: one for each school + one system-wide, all clearly in
        # the PAST so anything posted mid-test is provably the newest.
        # `details` is inlined as jsonb literals — a bound dict does not adapt
        # through the raw DBAPI driver.
        base = datetime.now(UTC)
        await s.execute(
            text(
                "INSERT INTO system_alerts (id, school_id, at, severity, code, details) "
                "VALUES (:a, :sa, :t1, 'critical', 'audit.chain_break', "
                "'{\"error_count\": 1, \"errors\": [\"hash mismatch @ event 2\"]}'::jsonb), "
                "(:b_op, :sb, :t2, 'info', 'system.notice', "
                "'{\"message\": \"term dates reminder\"}'::jsonb), "
                "(:w, NULL, :t3, 'warning', 'update.available', "
                "'{\"min_version\": \"1.2.0\"}'::jsonb)"
            ),
            {
                "a": alert_a,
                "sa": school_a,
                "t1": (base - timedelta(minutes=120)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "b_op": alert_b,
                "sb": school_b,
                "t2": (base - timedelta(minutes=60)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "w": alert_w,
                "t3": (base - timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            },
        )
        await s.commit()

    def token(user: uuid4) -> str:
        school = school_a if user == op_a else school_b
        t, _ = create_access_token(
            user_id=user, school_id=school, token_version=1, session_id=uuid4()
        )
        return t

    return World(
        token_op=token(op_a),
        token_staff=token(staff_b),
        school_a=school_a,
        school_b=school_b,
        device_b_pending=device_pending,
        device_b_active=device_active,
        alert_a=alert_a,
        alert_b=alert_b,
        alert_w=alert_w,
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
    w.url = migrated_url
    return w


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _list_alerts(world: World, token: str):
    return await world.client.get(
        "/api/v1/system/alerts", headers=_auth(token)
    )


async def test_operator_sees_every_schools_alerts_newest_first(world: World) -> None:
    r = await _list_alerts(world, world.token_op)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    mine = {
        i["id"]: i
        for i in items
        if i["id"] in {str(world.alert_a), str(world.alert_b), str(world.alert_w)}
    }
    # one alert for school A, one for school B, one system-wide
    assert len(mine) == 3
    # newest-first among mine: update.available (system-wide, -30m) →
    # system.notice (school B, -60m) → audit.chain_break (school A, -120m)
    order = [i["id"] for i in items if i["id"] in mine]
    assert order == [str(world.alert_w), str(world.alert_b), str(world.alert_a)]
    assert mine[str(world.alert_w)]["school_id"] is None  # system-wide visible
    assert mine[str(world.alert_b)]["school_id"] == str(world.school_b)
    assert mine[str(world.alert_a)]["school_id"] == str(world.school_a)
    assert mine[str(world.alert_a)]["severity"] == "critical"
    assert mine[str(world.alert_a)]["details"]["error_count"] == 1


async def test_non_super_admin_cannot_touch_the_console(world: World) -> None:
    r = await _list_alerts(world, world.token_staff)
    assert r.status_code == 403, r.text
    r = await world.client.post(
        "/api/v1/system/alerts",
        headers=_auth(world.token_staff),
        json={"code": "system.notice", "details": {"x": 1}},
    )
    assert r.status_code == 403, r.text


async def test_system_routes_require_a_bearer(world: World) -> None:
    r = await _list_alerts(world, "")
    assert r.status_code == 401, r.text


async def test_operator_posts_a_notice_that_appears_in_the_feed(world: World) -> None:
    r = await world.client.post(
        "/api/v1/system/alerts",
        headers=_auth(world.token_op),
        json={
            "code": "update.available",
            "severity": "warning",
            "details": {"min_markbook_version": "1.3.0", "channels": ["android"]},
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["code"] == "update.available"
    # The posted notice carries a `now` timestamp while every seeded alert is in
    # the past, so it is the newest row in the whole (session-shared) box.
    body = (await _list_alerts(world, world.token_op)).json()
    assert body["items"][0]["code"] == "update.available"
    assert body["items"][0]["details"]["min_markbook_version"] == "1.3.0"


async def test_operator_registers_a_school_into_the_registry(world: World) -> None:
    r = await world.client.post(
        "/api/v1/system/schools",
        headers={**_auth(world.token_op), "Idempotency-Key": str(uuid4())},
        json={"name": "Brightfield College"},
    )
    assert r.status_code == 201, r.text
    new_id = r.json()["id"]
    names = {
        row["name"]
        for row in (
            await world.client.get("/api/v1/system/schools", headers=_auth(world.token_op))
        ).json()
    }
    assert "Brightfield College" in names
    assert str(new_id) and len(str(new_id)) == 36


async def test_operator_approves_another_schools_first_pending_device(world: World) -> None:
    r = await world.client.post(
        f"/api/v1/system/schools/{world.school_b}/devices/{world.device_b_pending}/approve-first",
        headers={**_auth(world.token_op), "Idempotency-Key": str(uuid4())},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"pending_approval": False}

    # read back under school B's own tenant context (RLS on `devices`)
    from app.platform.db import set_tenant_context

    async with async_sessionmaker(
        create_async_engine(world.url)
    )() as s:
        await s.begin()
        await set_tenant_context(s, str(world.school_b))
        row = (
            await s.execute(
                text("SELECT pending_approval FROM devices WHERE id = :id"),
                {"id": world.device_b_pending},
            )
        ).one()
        await s.rollback()
    assert row.pending_approval is False


async def test_approve_first_refuses_an_already_approved_device(world: World) -> None:
    r = await world.client.post(
        f"/api/v1/system/schools/{world.school_b}/devices/{world.device_b_active}/approve-first",
        headers={**_auth(world.token_op), "Idempotency-Key": str(uuid4())},
    )
    assert r.status_code == 404, r.text
