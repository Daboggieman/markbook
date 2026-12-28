"""Device-gated login (round-1 D1 + follow-up) — the gate's core rules at the
service layer, on fresh schools where the bootstrap can be observed:
  1. First login under a school with NO active devices registers its device
     AND mints its server-issued token (the owner's bootstrap ruling).
  2. A registered device signs in by presenting BOTH its identity and its
     token (user-agnostic — the device is the gate, not the account).
  3. An unknown identity is rejected and recorded PENDING; an administrator's
     approval lets the device sign in, and the token is minted at its first
     login after approval.
  4. A registered device's token is required: a missing or wrong token is
     rejected even when the identity is known (cleared browser data).
  5. Revoking the ONLY device re-opens the bootstrap (never locked out);
     revoking one of several bars it while another active device exists.
  6. A super admin self-bootstraps: an unknown browser of the school's
     root registers + mints even while other devices exist, and a pending
     row of theirs self-approves (owner ruling 2026-12-27) — leftover
     devices can never lock the school's own admin out of their school.
A login without a device identity is rejected.
"""

import hashlib
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.identity.service import IdentityService, hash_password
from app.platform import throttling
from app.platform.db import set_tenant_context
from app.platform.errors import DEVICE_NOT_REGISTERED, ProblemError

PASSWORD = "correct-horse-battery-staple"


class _FakeRedis:
    """Minimal async stand-in for the throttle's counter surface."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def get(self, key: str):
        return self.data.get(key)

    async def incr(self, key: str) -> int:
        self.data[key] = str(int(self.data.get(key, "0")) + 1)
        return int(self.data[key])

    async def expire(self, key: str, _seconds: int) -> None:
        return None


@pytest.fixture
async def maker(migrated_url: str):
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(migrated_url)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def fake_redis(monkeypatch) -> _FakeRedis:
    fake = _FakeRedis()
    monkeypatch.setattr(throttling, "get_redis", lambda: fake)
    return fake


async def _seed_user(
    maker: async_sessionmaker, email: str, *, super_admin: bool = False
) -> tuple[UUID, UUID]:
    """A fresh school + one active user in it."""
    school_id, user_id = uuid4(), uuid4()
    pw = hash_password(PASSWORD)
    async with maker() as s:
        await s.execute(
            text("INSERT INTO schools (id, name) VALUES (:id, 'Gate school')"),
            {"id": str(school_id)},
        )
        await s.execute(
            text(
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :school, :email, 'gateuser', :pw, :admin, 'active', 1, 0)"
            ),
            {
                "id": str(user_id),
                "school": str(school_id),
                "email": email,
                "pw": pw,
                "admin": super_admin,
            },
        )
        await s.commit()
    return school_id, user_id


async def _seed_extra_user(maker: async_sessionmaker, school_id: UUID, email: str):
    pw = hash_password(PASSWORD)
    async with maker() as s:
        await s.execute(
            text(
                "INSERT INTO users (id, school_id, email, username, password_hash, "
                "is_super_admin, status, token_version, failed_login_count) "
                "VALUES (:id, :school, :email, 'extra', :pw, false, 'active', 1, 0)"
            ),
            {"id": str(uuid4()), "school": str(school_id), "email": email, "pw": pw},
        )
        await s.commit()


async def _login(
    maker: async_sessionmaker,
    school_id: UUID,
    email: str,
    device_id: str,
    token: str | None = None,
) -> str | None:
    """Sign in; returns the device_token minted by this login, or None."""
    async with maker() as session:
        await set_tenant_context(session, str(school_id))
        response, _ = await IdentityService(session).login(
            school_id=school_id,
            email=email,
            password=PASSWORD,
            device_id=device_id,
            device_token=token,
        )
        await session.commit()
    return response.device_token


async def _login_rejected(
    maker: async_sessionmaker,
    school_id: UUID,
    email: str,
    device_id: str,
    token: str | None = None,
) -> ProblemError:
    async with maker() as session:
        await set_tenant_context(session, str(school_id))
        with pytest.raises(ProblemError) as exc:
            await IdentityService(session).login(
                school_id=school_id,
                email=email,
                password=PASSWORD,
                device_id=device_id,
                device_token=token,
            )
        return exc.value


async def _device_id_of(
    maker: async_sessionmaker, school_id: UUID, identity: str
) -> tuple[UUID, bool] | None:
    """(device id, pending_approval) for the identity's row, or None."""
    async with maker() as s:
        await set_tenant_context(s, str(school_id))
        row = (
            await s.execute(
                text(
                    "SELECT id, pending_approval FROM devices "
                    "WHERE school_id = :s AND identity = :i"
                ),
                {"s": str(school_id), "i": identity},
            )
        ).first()
        await s.commit()
    if row is None:
        return None
    return UUID(str(row[0])), bool(row[1])


async def _token_hash_of(maker: async_sessionmaker, school_id: UUID, identity: str) -> bytes | None:
    """The stored identity_token_hash (must be the SHA-256, never the raw
    token) for the device, or None when the device has no hash yet."""
    async with maker() as s:
        await set_tenant_context(s, str(school_id))
        row = (
            await s.execute(
                text(
                    "SELECT identity_token_hash FROM devices WHERE school_id = :s AND identity = :i"
                ),
                {"s": str(school_id), "i": identity},
            )
        ).first()
        await s.commit()
    if row is None or row[0] is None:
        return None
    return bytes(row[0])


async def test_first_login_registers_and_mints_then_token_is_required(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, _ = await _seed_user(maker, "owner@g.local")

    # First login under a school with no devices: registers + mints a token.
    token = await _login(maker, school, "owner@g.local", "DEV-A")
    assert token is not None

    # Same identity + token signs in again; the token is NOT re-minted.
    again = await _login(maker, school, "owner@g.local", "DEV-A", token=token)
    assert again is None

    # Same identity WITHOUT the token is rejected (cleared browser data).
    err = await _login_rejected(maker, school, "owner@g.local", "DEV-A")
    assert err.code == DEVICE_NOT_REGISTERED
    assert err.status == 403

    # A wrong token is rejected too.
    err = await _login_rejected(maker, school, "owner@g.local", "DEV-A", token="nope")
    assert err.code == DEVICE_NOT_REGISTERED


async def test_registered_devices_token_serves_any_school_user(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, _ = await _seed_user(maker, "owner@g.local")
    token = await _login(maker, school, "owner@g.local", "DEV-A")
    assert token is not None

    await _seed_extra_user(maker, school, "minion@g.local")
    # The SAME registered device (identity + token) lets another user of the
    # school sign in — the gate is the device, not the account.
    assert await _login(maker, school, "minion@g.local", "DEV-A", token) is None


async def test_unknown_device_rejected_pending_then_approval_mints_and_succeeds(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, _ = await _seed_user(maker, "owner@g.local")
    await _login(maker, school, "owner@g.local", "DEV-A")  # school has a device

    err = await _login_rejected(maker, school, "owner@g.local", "DEV-B")
    assert err.code == DEVICE_NOT_REGISTERED
    assert err.status == 403

    device_id, pending = await _device_id_of(maker, school, "DEV-B")
    assert device_id is not None and pending is True  # recorded pending

    async with maker() as session:
        await set_tenant_context(session, str(school))
        svc = IdentityService(session)
        assert await svc.approve_device(school_id=school, device_id=device_id) is True
        await session.commit()

    # First login after approval (tokenless so far) mints the token.
    dev_b_token = await _login(maker, school, "owner@g.local", "DEV-B")
    assert dev_b_token is not None
    # And it signs in from then on.
    await _login(maker, school, "owner@g.local", "DEV-B", dev_b_token)


async def test_missing_device_identity_is_rejected(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, _ = await _seed_user(maker, "owner@g.local")
    err = await _login_rejected(maker, school, "owner@g.local", "")
    assert err.code == DEVICE_NOT_REGISTERED
    assert err.status == 403


async def test_revoking_only_device_reopens_bootstrap(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, user = await _seed_user(maker, "owner@g.local")
    await _login(maker, school, "owner@g.local", "DEV-A")
    device_id, _ = await _device_id_of(maker, school, "DEV-A")
    assert device_id is not None

    async with maker() as session:
        await set_tenant_context(session, str(school))
        svc = IdentityService(session)
        assert (
            await svc.revoke_device(
                user_id=user, school_id=school, device_id=device_id, is_manager=False
            )
            is True
        )
        await session.commit()

    # No active devices remain → the next login re-registers + re-mints.
    token = await _login(maker, school, "owner@g.local", "DEV-C")
    assert token is not None


async def test_revoked_device_rejected_while_another_active_device_exists(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, user = await _seed_user(maker, "owner@g.local")
    await _login(maker, school, "owner@g.local", "DEV-A")  # active device A

    # Get DEV-B registered-and-approved so the school holds two active devices.
    err = await _login_rejected(maker, school, "owner@g.local", "DEV-B")
    assert err.code == DEVICE_NOT_REGISTERED
    dev_b_id, _ = await _device_id_of(maker, school, "DEV-B")
    assert dev_b_id is not None
    async with maker() as session:
        await set_tenant_context(session, str(school))
        svc = IdentityService(session)
        await svc.approve_device(school_id=school, device_id=dev_b_id)
        await session.commit()

    async with maker() as session:
        await set_tenant_context(session, str(school))
        svc = IdentityService(session)
        await svc.revoke_device(
            user_id=user, school_id=school, device_id=dev_b_id, is_manager=False
        )
        await session.commit()

    # DEV-B is now revoked and another device is still active → still rejected.
    err = await _login_rejected(maker, school, "owner@g.local", "DEV-B")
    assert err.code == DEVICE_NOT_REGISTERED


async def test_revoked_device_rejected_even_with_its_old_token(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, user = await _seed_user(maker, "owner@g.local")
    token = await _login(maker, school, "owner@g.local", "DEV-A")
    assert token is not None  # this token was valid...

    device_id, _ = await _device_id_of(maker, school, "DEV-A")
    assert device_id is not None
    async with maker() as session:
        await set_tenant_context(session, str(school))
        svc = IdentityService(session)
        await svc.revoke_device(
            user_id=user, school_id=school, device_id=device_id, is_manager=False
        )
        await session.commit()

    # ...but a revoked device is barred even while presenting it.
    err = await _login_rejected(maker, school, "owner@g.local", "DEV-A", token=token)
    assert err.code == DEVICE_NOT_REGISTERED
    # And it must not mint a fresh token in the process.
    assert await _token_hash_of(maker, school, "DEV-A") == hashlib.sha256(token.encode()).digest()


async def test_database_stores_only_the_token_hash_never_the_raw_token(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, _ = await _seed_user(maker, "owner@g.local")
    token = await _login(maker, school, "owner@g.local", "DEV-A")
    assert token is not None

    stored = await _token_hash_of(maker, school, "DEV-A")
    assert stored is not None
    # A SHA-256 digest is 32 bytes; the raw url-safe token must not appear.
    assert len(stored) == hashlib.sha256().digest_size
    assert stored != token.encode()
    assert stored == hashlib.sha256(token.encode()).digest()

    # Signing in again with the right token does NOT re-mint or change the hash.
    again = await _login(maker, school, "owner@g.local", "DEV-A", token=token)
    assert again is None
    assert await _token_hash_of(maker, school, "DEV-A") == stored


async def test_super_admin_self_bootstraps_unknown_device_while_other_devices_exist(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    school, _ = await _seed_user(maker, "owner@admin.local", super_admin=True)
    await _seed_extra_user(maker, school, "minion@teacher.local")

    # The school's first device is the teacher's (fresh-school bootstrap).
    assert await _login(maker, school, "minion@teacher.local", "TEACHER-A") is not None

    # The super admin's brand-new browser self-registers + mints without an
    # approver — leftover devices can no longer lock the root out (the deadlock
    # the owner reported on 2026-12-27).
    token = await _login(maker, school, "owner@admin.local", "ADMIN-B")
    assert token is not None
    _, pending = await _device_id_of(maker, school, "ADMIN-B")
    assert pending is False  # registered straight through, never pending

    # And it signs in from then on with the minted token.
    assert await _login(maker, school, "owner@admin.local", "ADMIN-B", token) is None


async def test_super_admin_pending_device_self_approves(
    maker: async_sessionmaker, fake_redis: _FakeRedis
) -> None:
    from app.identity.repository import IdentityRepository

    school, user = await _seed_user(maker, "owner@admin.local", super_admin=True)
    await _seed_extra_user(maker, school, "minion@teacher.local")
    assert await _login(maker, school, "minion@teacher.local", "TEACHER-A") is not None

    # A pending row recorded before this ruling (as the old gate would have for
    # an unknown browser) carries the super admin's identity.
    async with maker() as s:
        await set_tenant_context(s, str(school))
        await IdentityRepository(s).create_pending_device(school, user, "ADMIN-STUCK")
        await s.commit()

    # Logging in from that pending device self-approves + mints its token.
    token = await _login(maker, school, "owner@admin.local", "ADMIN-STUCK")
    assert token is not None
    _, pending = await _device_id_of(maker, school, "ADMIN-STUCK")
    assert pending is False
