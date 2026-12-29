"""Audit-cron → universal-system alert wiring (owner ruling 2026-12-29, item 5).

The nightly `verify_chains` job previously only logged a break + bumped a
counter. The ruling: the alert is sent to the universal system with details.
This test proves the transport: seed a school whose audit chain is tampered,
run the real `verify_chains` job against that DB, and assert a
`system_alerts` row (`code = audit.chain_break`) naming the school and
carrying the error messages — while an intact school records nothing.
"""
# ruff: noqa: S608  - fixed literal SQL seeding against the test DB owner.

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.access.service import Actor
from app.audit.service import AuditService
from app.platform import db as platform_db
from app.platform.db import set_tenant_context

pytestmark = pytest.mark.db


async def _seed_two_schools(maker: async_sessionmaker) -> tuple[UUID, UUID]:
    """school_ok (intact chain) and school_broken (2 events, first tampered)."""
    school_ok, school_broken = uuid4(), uuid4()
    user_ok, user_broken = uuid4(), uuid4()
    actor_ok = Actor(user_id=user_ok, school_id=school_ok, token_version=1, session_id=uuid4())
    actor_broken = Actor(
        user_id=user_broken, school_id=school_broken, token_version=1, session_id=uuid4()
    )

    # users are RLS tenant rows → insert under each school's context.
    for school_id, user_id, email in (
        (school_ok, user_ok, "ok@x.local"),
        (school_broken, user_broken, "brk@x.local"),
    ):
        async with maker() as s:
            async with s.begin():
                await set_tenant_context(s, str(school_id))
                await s.execute(
                    text("INSERT INTO schools (id, name) VALUES (:a, :n)"),
                    {"a": school_id, "n": email.split("@")[0]},
                )
                await s.execute(
                    text(
                        "INSERT INTO users (id, school_id, email, username, password_hash, "
                        "is_super_admin, status, token_version, failed_login_count, full_name) "
                        "VALUES (:id, :s, :em, :un, 'x', false, 'active', 1, 0, :fn)"
                    ),
                    {
                        "id": user_id,
                        "s": school_id,
                        "em": email,
                        "un": email.split("@")[0],
                        "fn": email.split("@")[0],
                    },
                )
            await s.commit()

    # Write a two-event intact chain; then tamper school_broken's first event.
    first_broken_id: UUID | None = None
    for actor, school_id in ((actor_ok, school_ok), (actor_broken, school_broken)):
        async with maker() as s:
            service = AuditService(s, actor)
            await service.write(
                "student.created",
                entity_type="student",
                entity_id=uuid4(),
                after={"name": "First"},
                request_id=str(uuid4()),
            )
            first_id = await service.write(
                "student.updated",
                entity_type="student",
                entity_id=uuid4(),
                before={"name": "First"},
                after={"name": "Second"},
                request_id=str(uuid4()),
            )
            if school_id == school_broken:
                first_broken_id = first_id
            await s.commit()

    # Tamper the first event of the broken school: change a content column so
    # the stored `hash` no longer matches the recomputed one.
    assert first_broken_id is not None
    async with maker() as s:
        await s.execute(
            text("UPDATE audit_events SET after = '{\"name\":\"FORGED\"}'::jsonb WHERE id = :id"),
            {"id": first_broken_id},
        )
        await s.commit()
    return school_ok, school_broken


async def test_broken_chain_writes_a_system_alert_with_details(
    migrated_url: str, monkeypatch
) -> None:
    engine = create_async_engine(migrated_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    # verify_chains imports get_sessionmaker at call time — the patched one.
    monkeypatch.setattr(platform_db, "get_sessionmaker", lambda: maker)

    school_ok, school_broken = await _seed_two_schools(maker)

    from app.audit.jobs import verify_chains

    await verify_chains(ctx={})

    async with maker() as s:
        rows = (
            await s.execute(
                text(
                    "SELECT school_id, severity, code, details FROM system_alerts "
                    "WHERE school_id IN (:ok, :brk) ORDER BY at ASC"
                ),
                {"ok": school_ok, "brk": school_broken},
            )
        ).all()
    # exactly the broken school's alert — the intact school records nothing,
    # and the alert carries the detail the operator needs.
    assert len(rows) == 1, f"expected only the broken school's alert, got {rows}"
    school_id, severity, code, details = rows[0]
    assert school_id == school_broken
    assert severity == "critical"
    assert code == "audit.chain_break"
    assert details["error_count"] == 1
    assert isinstance(details["errors"], list) and len(details["errors"]) >= 1
    assert details["job"] == "audit.verify_chains"


async def test_intact_schools_record_no_alert(migrated_url: str, monkeypatch) -> None:
    """A break elsewhere must never produce an alert for a school whose own
    chain is intact (the job alerts per broken school only)."""
    engine = create_async_engine(migrated_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(platform_db, "_sessionmaker", maker)
    monkeypatch.setattr(platform_db, "get_sessionmaker", lambda: maker)

    intact = uuid4()
    actor = Actor(user_id=uuid4(), school_id=intact, token_version=1, session_id=uuid4())
    async with maker() as s:
        async with s.begin():
            await set_tenant_context(s, str(intact))
            await s.execute(
                text("INSERT INTO schools (id, name) VALUES (:a, 'Intact Only')"),
                {"a": intact},
            )
            await s.execute(
                text(
                    "INSERT INTO users (id, school_id, email, username, password_hash, "
                    "is_super_admin, status, token_version, failed_login_count, full_name) "
                    "VALUES (:id, :s, :em, :un, 'x', false, 'active', 1, 0, :fn)"
                ),
                {
                    "id": actor.user_id,
                    "s": intact,
                    "em": "ok@x.local",
                    "un": "ok",
                    "fn": "ok",
                },
            )
        await s.commit()
        service = AuditService(s, actor)
        await service.write(
            "student.created",
            entity_type="student",
            entity_id=uuid4(),
            after={"name": "First"},
            request_id=str(uuid4()),
        )
        await s.commit()

    from app.audit.jobs import verify_chains

    await verify_chains(ctx={})

    async with maker() as s:
        count = (
            await s.execute(
                text("SELECT count(*) FROM system_alerts WHERE school_id = :a"),
                {"a": intact},
            )
        ).scalar_one()
    assert count == 0, "an intact school must not produce an alert"
