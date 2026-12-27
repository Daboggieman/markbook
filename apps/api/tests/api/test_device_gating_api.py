"""Device-gated login (round-1 D1 + follow-up) — the HTTP wiring end to end.

The login route addresses the Seed School (the single tenant at launch), so
the gate is driven over real HTTP there:

  - a registered device (identity + server-issued token) signs in; the first
    tokenized login mints and returns the token;
  - a registered device WITHOUT its token (or with a wrong one) is rejected
    with a clear DEVICE_NOT_REGISTERED message;
  - an unknown device is rejected and recorded as a PENDING device an
    administrator can see and approve; approving it lets that device sign in
    (its token is minted at its first login after approval);
  - without a device identity, login is rejected outright;
  - list /devices is scoped: a manager sees the whole school, everyone else
    only their own; and approving requires devices.manage.

The throttle is backed by Redis in production; tests fake it (the throttle
itself is pinned in test_throttling.py).
"""

from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.identity.service import hash_password
from app.identity.tokens import create_access_token
from app.platform import db as platform_db
from app.platform import throttling

pytestmark = pytest.mark.db

SEED_SCHOOL = UUID("00000000-0000-7000-8000-000000000001")
PASSWORD = "correct-horse-battery-staple"
LOGIN_URL = "/api/v1/auth/login"
DEVICES_URL = "/api/v1/sync/devices"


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


async def _insert_user(
    conn,
    user_id: UUID,
    email: str,
    *,
    is_admin: bool,
) -> None:
    await conn.execute(
        text(
            "INSERT INTO users (id, school_id, email, username, password_hash, "
            "is_super_admin, status, token_version, failed_login_count) "
            "VALUES (:id, :school, :email, :username, :pw, false, 'active', 1, 0)"
        ),
        {
            "id": str(user_id),
            "school": str(SEED_SCHOOL),
            "email": email,
            "username": email.split("@")[0],
            "pw": hash_password(PASSWORD),
        },
    )
    if is_admin:
        role = uuid4()
        await conn.execute(
            text(
                "INSERT INTO roles (id, school_id, name, is_super_admin) VALUES (:i, :s, :n, false)"
            ),
            {"i": str(role), "s": str(SEED_SCHOOL), "n": f"Device manager {uuid4().hex[:8]}"},
        )
        await conn.execute(
            text(
                "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
                "VALUES (:r, 'devices.manage', 'school')"
            ),
            {"r": str(role)},
        )
        await conn.execute(
            text(
                "INSERT INTO user_roles (user_id, role_id, school_id, granted_by) "
                "VALUES (:u, :r, :s, NULL)"
            ),
            {"u": str(user_id), "r": str(role), "s": str(SEED_SCHOOL)},
        )


async def _seed_known_device(
    conn,
    user_id: UUID,
    identity: str,
) -> None:
    """A pre-registered, active login device (as if an earlier sign-in or an
    administrator had registered it), awaiting its first tokenized login. The
    world does not rely on the first-login bootstrap — that rule is exercised
    at the service layer on fresh schools, where the Seed School is shared
    across HTTP tests."""
    await conn.execute(
        text(
            "INSERT INTO devices (id, school_id, user_id, identity) "
            "VALUES (:id, :school, :user, :identity) ON CONFLICT DO NOTHING"
        ),
        {
            "id": str(uuid4()),
            "school": str(SEED_SCHOOL),
            "user": str(user_id),
            "identity": identity,
        },
    )


@pytest.fixture
async def world(migrated_url: str, monkeypatch):
    """App wired to the migrated testcontainer + faked throttle + seeded users."""
    engine = create_async_engine(migrated_url)
    monkeypatch.setattr(
        platform_db,
        "_sessionmaker",
        async_sessionmaker(engine, expire_on_commit=False),
    )
    from app.main import create_app

    app = create_app()

    admin_id, teacher_id = uuid4(), uuid4()
    admin_email = f"gateadmin{uuid4().hex[:8]}@g.local"
    teacher_email = f"gateteach{uuid4().hex[:8]}@g.local"
    admin_dev = f"ADM-{uuid4().hex[:8]}"
    async with engine.begin() as conn:
        await _insert_user(conn, admin_id, admin_email, is_admin=True)
        await _insert_user(conn, teacher_id, teacher_email, is_admin=False)
        await _seed_known_device(conn, admin_id, admin_dev)

    fake = _FakeRedis()
    monkeypatch.setattr(throttling, "get_redis", lambda: fake)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield SimpleNamespace(
            admin=SimpleNamespace(id=admin_id, email=admin_email, dev=admin_dev),
            teacher=SimpleNamespace(id=teacher_id, email=teacher_email),
            client=client,
        )
    await engine.dispose()


def _login(
    world: SimpleNamespace,
    email: str,
    device_id: str | None,
    token: str | None = None,
):
    body = {"email": email, "password": PASSWORD}
    if device_id is not None:
        body["device_id"] = device_id
    if token is not None:
        body["device_token"] = token
    return world.client.post(LOGIN_URL, json=body)


def _headers(token: str, *, idempotency: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if idempotency is not None:
        headers["Idempotency-Key"] = idempotency
    return headers


def _token(world: SimpleNamespace, user_id: UUID) -> str:
    access, _ = create_access_token(
        user_id=user_id,
        school_id=SEED_SCHOOL,
        token_version=1,
        session_id=uuid4(),
    )
    return access


async def test_registered_device_signs_in_mints_token_and_requires_it(
    world: SimpleNamespace,
) -> None:
    # First tokenized login of the seeded device mints + returns its token.
    r = await _login(world, world.admin.email, world.admin.dev)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["device_token"]
    admin_token = body["access_token"]

    # Signing in again with the token passes.
    r = await _login(world, world.admin.email, world.admin.dev, token=body["device_token"])
    assert r.status_code == 200, r.text

    # A registered device WITHOUT its token is rejected with clear guidance.
    r = await _login(world, world.admin.email, world.admin.dev)
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "DEVICE_NOT_REGISTERED"
    assert "credential" in r.json()["detail"]

    # A wrong token is rejected too.
    r = await _login(world, world.admin.email, world.admin.dev, token="wrong")
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "DEVICE_NOT_REGISTERED"

    listed = await world.client.get(DEVICES_URL, headers=_headers(admin_token))
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    mine = [d for d in items if d["identity"] == world.admin.dev]
    assert mine, items
    assert mine[0]["pending_approval"] is False
    assert mine[0]["revoked_at"] is None
    # The device token is a secret: neither its hash nor the sync key may
    # ever leave the API in a list response.
    assert "identity_token_hash" not in mine[0], items
    assert "device_key" not in mine[0], items


async def test_unregistered_device_rejected_recorded_pending_then_approved(
    world: SimpleNamespace,
) -> None:
    r = await _login(world, world.admin.email, world.admin.dev)
    assert r.status_code == 200, r.text
    admin_token = r.json()["access_token"]

    # teacher's unknown device is rejected
    r = await _login(world, world.teacher.email, "DEV-B2")
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "DEVICE_NOT_REGISTERED"

    # the manager sees it as pending next to the active device
    listed = await world.client.get(DEVICES_URL, headers=_headers(admin_token))
    items = listed.json()["items"]
    pending = [d for d in items if d["identity"] == "DEV-B2"]
    active = [d for d in items if d["identity"] == world.admin.dev]
    assert len(pending) == 1, items
    assert pending[0]["pending_approval"] is True
    assert len(active) == 1, items
    assert active[0]["pending_approval"] is False

    # approve it — the teacher's first login after approval mints its token
    dev_b_id = pending[0]["id"]
    approved = await world.client.post(
        f"{DEVICES_URL}/{dev_b_id}/approve",
        headers=_headers(admin_token, idempotency=str(uuid4())),
    )
    assert approved.status_code == 200, approved.text

    r = await _login(world, world.teacher.email, "DEV-B2")
    assert r.status_code == 200, r.text
    dev_b_token = r.json().get("device_token")
    assert dev_b_token

    # and it signs in from then on with that token
    r = await _login(world, world.teacher.email, "DEV-B2", token=dev_b_token)
    assert r.status_code == 200, r.text


async def test_non_manager_sees_only_own_devices(world: SimpleNamespace) -> None:
    await _login(world, world.admin.email, world.admin.dev)  # admin's device

    # register+approve a device for the teacher
    await _login(world, world.teacher.email, "DEV-B3")  # rejected → pending
    admin_token = _token(world, world.admin.id)
    listed = await world.client.get(DEVICES_URL, headers=_headers(admin_token))
    pending = [d for d in listed.json()["items"] if d["identity"] == "DEV-B3"]
    await world.client.post(
        f"{DEVICES_URL}/{pending[0]['id']}/approve",
        headers=_headers(admin_token, idempotency=str(uuid4())),
    )

    teacher_token = _token(world, world.teacher.id)
    listed = await world.client.get(DEVICES_URL, headers=_headers(teacher_token))
    identities = {d["identity"] for d in listed.json()["items"]}
    assert identities == {"DEV-B3"}, identities  # admin's device is filtered out


async def test_approving_requires_devices_manage(world: SimpleNamespace) -> None:
    await _login(world, world.admin.email, world.admin.dev)
    admin_token = _token(world, world.admin.id)
    listed = await world.client.get(DEVICES_URL, headers=_headers(admin_token))
    some_id = listed.json()["items"][0]["id"]

    teacher_token = _token(world, world.teacher.id)
    r = await world.client.post(
        f"{DEVICES_URL}/{some_id}/approve",
        headers=_headers(teacher_token, idempotency=str(uuid4())),
    )
    assert r.status_code in (403, 404), r.text


async def test_login_without_device_identity_rejected(world: SimpleNamespace) -> None:
    r = await _login(world, world.admin.email, None)
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "DEVICE_NOT_REGISTERED"
