"""Refresh-token rotation and reuse detection (spec §7.1).

Security notes (docs/handover_docs/07-security-notes.md, "Refresh token
rotation and reuse detection"): "If a rotated token is presented again (a
replay), the whole session family is revoked — not just the token."

These tests pin the controls that guard that promise:
  1. Rotation carries the old hash forward (previous_refresh_token_hash).
  2. A replay of a rotated-away token raises REFRESH_REUSED.
  3. That revocation PERSISTS even though the service raises — the refresh
     router commits only on the success path, so the service must commit
     the revocation itself before raising (regression: the reuse branch
     used to raise with the revocations uncommitted, which rolled back on
     the router's implicit rollback and kept the thief's session alive).
  4. The whole family (all the user's sessions) is revoked and token_version
     is bumped so outstanding access tokens die within one cache TTL.
"""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.identity.service import IdentityService, generate_refresh_token, hash_refresh_token
from app.platform.errors import REFRESH_REUSED, ProblemError


@pytest.fixture
async def maker(migrated_url: str):
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(migrated_url)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _seed_user_with_session(maker: async_sessionmaker) -> tuple[dict, str]:
    """A school, an active user, and one live session holding a refresh token."""
    school_id, user_id, session_id = uuid4(), uuid4(), uuid4()
    async with maker() as s:
        await s.execute(
            text("INSERT INTO schools (id, name) VALUES (:id, 'Reuse school')"),
            {"id": str(school_id)},
        )
        await s.execute(
            text(
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :school, 'reuse@local', 'reuse', 'x', false, 'active', 1, 0)"
            ),
            {"id": str(user_id), "school": str(school_id)},
        )
        refresh = generate_refresh_token()
        await s.execute(
            text(
                "INSERT INTO sessions (id, school_id, user_id, refresh_token_hash, "
                "expires_at) VALUES (:id, :school, :user, decode(:h, 'hex'), "
                "(now() + interval '14 days'))"
            ),
            {
                "id": str(session_id),
                "school": str(school_id),
                "user": str(user_id),
                "h": hash_refresh_token(refresh).hex(),
            },
        )
        await s.commit()
    return {"user_id": user_id, "session_id": session_id}, refresh


async def _row(maker: async_sessionmaker, sql: str, params: dict):
    async with maker() as s:
        result = await s.execute(text(sql), params)
        return result.fetchone()


async def test_rotation_carries_old_hash_as_reuse_canary(maker: async_sessionmaker) -> None:
    _, r1 = await _seed_user_with_session(maker)
    async with maker() as session:
        svc = IdentityService(session)
        response = await svc.refresh(r1)
        await session.commit()

    row = await _row(
        maker,
        "SELECT encode(refresh_token_hash, 'hex'), "
        "encode(previous_refresh_token_hash, 'hex') "
        "FROM sessions WHERE encode(refresh_token_hash, 'hex') = :h",
        {"h": hash_refresh_token(response.refresh_token).hex()},
    )
    # the row's current hash is the NEW token's, and the old one was carried
    # forward as the previous (reuse-detection) hash — not discarded.
    assert row is not None
    assert row[1] == hash_refresh_token(r1).hex()


async def test_rotated_token_replay_revokes_family_and_bumps_version(
    maker: async_sessionmaker,
) -> None:
    seed, r1 = await _seed_user_with_session(maker)
    async with maker() as session:
        svc = IdentityService(session)
        await svc.refresh(r1)
        await session.commit()

    # Replay the rotated-away token → reuse → REFRESH_REUSED.
    async with maker() as session:
        svc = IdentityService(session)
        with pytest.raises(ProblemError) as exc:
            await svc.refresh(r1)
        assert exc.value.code == REFRESH_REUSED

    # The whole family is revoked (our session) …
    row = await _row(
        maker,
        "SELECT revoked_at FROM sessions WHERE id = :id",
        {"id": str(seed["session_id"])},
    )
    assert row is not None and row[0] is not None

    # … and token_version was bumped so outstanding access tokens die.
    version = await _row(
        maker,
        "SELECT token_version FROM users WHERE id = :id",
        {"id": str(seed["user_id"])},
    )
    assert version[0] == 2


async def test_unknown_token_is_plain_invalid(maker: async_sessionmaker) -> None:
    await _seed_user_with_session(maker)
    trash = generate_refresh_token()
    async with maker() as session:
        svc = IdentityService(session)
        with pytest.raises(ProblemError) as exc:
            await svc.refresh(trash)
        assert exc.value.code != REFRESH_REUSED  # no family data touched
        assert exc.value.status == 401


async def test_revocation_persists_after_raise(maker: async_sessionmaker) -> None:
    """The reuse revocation must survive the raise (regression guard).

    The refresh router commits only on the success path, so a reuse branch
    that raises with uncommitted revocations silently rolls them back. The
    service commits the revocation itself before raising; this test reads the
    DB with a fresh session to prove the writes landed.
    """
    seed, r1 = await _seed_user_with_session(maker)
    async with maker() as session:
        svc = IdentityService(session)
        await svc.refresh(r1)  # rotate → r1 becomes the previous hash
        await session.commit()

    async with maker() as session:
        svc = IdentityService(session)
        with pytest.raises(ProblemError):
            await svc.refresh(r1)

    version = await _row(
        maker,
        "SELECT token_version FROM users WHERE id = :id",
        {"id": str(seed["user_id"])},
    )
    assert version[0] == 2  # the bump happened even though `refresh` raised
