"""Audit hash-chain primitive tests (Phase 1 — spec §6.6).

Pure tests of canonical JSON stability and chain-link computation; the
write→verify round-trip against real Postgres lives in the DB tests
(tests/security/test_audit_chain_db.py).
"""

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.audit.service import canonical_json, compute_chain_hash


def test_canonical_json_is_deterministic() -> None:
    a = canonical_json({"action": "login", "entity_type": "session"})
    b = canonical_json({"entity_type": "session", "action": "login"})
    assert a == b


def test_canonical_json_sorts_keys() -> None:
    data = json.loads(canonical_json({"b": 1, "a": 2}))
    assert list(data.keys()) == ["a", "b"]


def test_canonical_json_excludes_hash_fields() -> None:
    """hash/prev_hash are excluded so a stored hash can't feed its own computation."""
    with_hash = canonical_json({"action": "x", "hash": "aa", "prev_hash": "bb"})
    without = canonical_json({"action": "x"})
    assert with_hash == without


def test_canonical_json_serializes_domain_types() -> None:
    school = uuid4()
    at = datetime(2026, 10, 26, 12, 0, 0, tzinfo=UTC)
    event_id = uuid4()
    out = json.loads(canonical_json({"school_id": school, "at": at, "entity_id": event_id}))
    assert out["school_id"] == str(school)
    assert out["at"] == "2026-10-26T12:00:00Z"
    assert out["entity_id"] == str(event_id)


def test_first_link_is_sha256_of_payload() -> None:
    event = {"action": "login", "school_id": str(uuid4())}
    h = compute_chain_hash(None, event)
    assert h == hashlib.sha256(canonical_json(event)).digest()


def test_chained_link_includes_previous_hash() -> None:
    event1 = {"action": "a"}
    event2 = {"action": "b"}
    h1 = compute_chain_hash(None, event1)
    h2 = compute_chain_hash(h1, event2)
    expected = hashlib.sha256(h1 + canonical_json(event2)).digest()
    assert h2 == expected


def test_tampering_first_event_breaks_the_chain() -> None:
    """Recomputing link 2 from a tampered link 1 must not reproduce the stored hash."""
    e1 = {"action": "create", "entity_id": str(uuid4())}
    e2 = {"action": "update", "school_id": str(uuid4())}
    h1 = compute_chain_hash(None, e1)
    h2_stored = compute_chain_hash(h1, e2)

    # Attacker edits event 1's payload; the recomputed chain diverges.
    e1_forged = {**e1, "action": "tampered"}
    h1_forged = compute_chain_hash(None, e1_forged)
    assert compute_chain_hash(h1_forged, e2) != h2_stored


async def test_concurrent_writes_do_not_fork_the_chain() -> None:
    """The load test (Phase 8) found the fork: two concurrent writes both read
    the same chain head. The per-school advisory lock in _last_stored_hash
    serializes appends; this test drives writes through two sessions and
    verifies the chain afterwards."""
    import asyncio
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.access.service import Actor
    from app.platform.db import set_tenant_context

    # the RLS db tests' fixture pattern: a throwaway postgres via testcontainers
    pytest.importorskip("testcontainers")
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", username="test", password="test") as pg:
        raw = pg.get_connection_url().replace("psycopg2", "psycopg")
        engine = create_async_engine(raw, pool_size=10, max_overflow=5)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE audit_events (id uuid primary key, school_id uuid, "
                    "at timestamptz, actor_id uuid, actor_ip inet, action text, "
                    "entity_type text, entity_id uuid, before jsonb, after jsonb, "
                    "reason text, request_id text, prev_hash bytea, hash bytea)"
                )
            )
        school = uuid4()

        async def write_one(i: int) -> None:
            async with maker() as s:
                async with s.begin():
                    await set_tenant_context(s, str(school))
                    actor = Actor(
                        user_id=uuid4(),
                        school_id=school,
                        token_version=1,
                        session_id=uuid4(),
                        is_super_admin=False,
                    )
                    from app.audit.service import AuditService

                    svc = AuditService(s, actor)
                    await svc.write("test.action", entity_type="test", after={"i": i})

        await asyncio.gather(*(write_one(i) for i in range(12)))

        async with maker() as s:
            from app.audit.service import AuditService

            svc = AuditService(
                s,
                Actor(
                    user_id=uuid4(),
                    school_id=school,
                    token_version=1,
                    session_id=uuid4(),
                    is_super_admin=False,
                ),
            )
            ok, errors = await svc.verify_chain(school)
        assert ok, errors
        await engine.dispose()


_TEST_TABLE = (
    "CREATE TABLE audit_events (id uuid primary key, school_id uuid, "
    "at timestamptz, actor_id uuid, actor_ip inet, action text, "
    "entity_type text, entity_id uuid, before jsonb, after jsonb, "
    "reason text, request_id text, prev_hash bytea, hash bytea)"
)


async def test_verify_school_chain_ok_intact_then_flags_tamper() -> None:
    """The nightly verifier's core seam: an intact chain verifies, an in-place
    payload edit (stored hash untouched) is flagged as tamper, and a school
    with no events verifies trivially."""
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.access.service import Actor
    from app.audit.service import AuditService, verify_school_chain

    pytest.importorskip("testcontainers")
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", username="test", password="test") as pg:
        raw = pg.get_connection_url().replace("psycopg2", "psycopg")
        engine = create_async_engine(raw, pool_size=5, max_overflow=2)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as conn:
            await conn.execute(text(_TEST_TABLE))
        school = uuid4()

        async def write_one(i: int) -> None:
            async with maker() as s:
                async with s.begin():
                    svc = AuditService(
                        s,
                        Actor(
                            user_id=uuid4(),
                            school_id=school,
                            token_version=1,
                            session_id=uuid4(),
                        ),
                    )
                    await svc.write("job.pass", entity_type="test", after={"i": i})

        for i in range(3):
            await write_one(i)

        async with maker() as s:
            ok, errors = await verify_school_chain(s, school)
        assert ok, errors

        # A school with no events verifies trivially (empty chain).
        async with maker() as s:
            ok, _ = await verify_school_chain(s, uuid4())
        assert ok

        # Tamper: rewrite a payload column in place, keeping the stored hash.
        async with maker() as s:
            await s.execute(
                text("UPDATE audit_events SET action = 'forged' WHERE school_id = :sid"),
                {"sid": school},
            )
            await s.commit()
        async with maker() as s:
            ok, errors = await verify_school_chain(s, school)
        assert not ok
        assert any("tamper detected" in err for err in errors)

        await engine.dispose()


async def test_verify_chains_job_alerts_on_a_broken_chain(monkeypatch) -> None:
    """The cron job: iterates schools, verifies each, and alerts exactly once
    per broken chain (valid chains don't count). Since owner ruling 2026-12-29
    (item 5) the alert lands in the universal system: a `system_alerts` row
    (code `audit.chain_break`) naming the broken school with its errors, PLUS
    the monotonic metric bump for paging."""
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.access.service import Actor
    from app.audit.service import AuditService
    from app.platform.metrics import metrics

    pytest.importorskip("testcontainers")
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", username="test", password="test") as pg:
        raw = pg.get_connection_url().replace("psycopg2", "psycopg")
        engine = create_async_engine(raw, pool_size=5, max_overflow=2)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with engine.begin() as conn:
            await conn.execute(text(_TEST_TABLE))
            # the universal system's alert box (migration 0016 DDL shape)
            await conn.execute(
                text(
                    "CREATE TABLE system_alerts (id uuid primary key, school_id uuid, "
                    "at timestamptz, severity varchar(20), code varchar(64), "
                    "details jsonb, seen boolean)"
                )
            )

        valid_school, broken_school = uuid4(), uuid4()

        async def write_one(school, i: int) -> None:
            async with maker() as s:
                async with s.begin():
                    svc = AuditService(
                        s,
                        Actor(
                            user_id=uuid4(),
                            school_id=school,
                            token_version=1,
                            session_id=uuid4(),
                        ),
                    )
                    await svc.write("job.pass", entity_type="test", after={"i": i})

        await write_one(valid_school, 1)
        await write_one(valid_school, 2)
        await write_one(broken_school, 1)
        async with maker() as s:  # tamper the broken school's only event
            await s.execute(
                text("UPDATE audit_events SET action = 'forged' WHERE school_id = :sid"),
                {"sid": broken_school},
            )
            await s.commit()

        monkeypatch.setattr("app.platform.db.get_sessionmaker", lambda: maker)
        from app.audit.jobs import verify_chains

        before = metrics.audit_chain_breaks._value.get()
        await verify_chains({})
        after = metrics.audit_chain_breaks._value.get()

        assert after == before + 1, "exactly one broken chain → one alert"
        async with maker() as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT school_id, severity, code, details FROM system_alerts"
                    )
                )
            ).all()
        assert len(rows) == 1, "valid chains must record no system alert"
        sid, severity, code, details = rows[0]
        assert sid == broken_school
        assert severity == "critical"
        assert code == "audit.chain_break"
        assert details["error_count"] == 1
        assert "tamper detected" in details["errors"][0]
        await engine.dispose()
