"""Per-user request budget over real HTTP (Phase 8, spec §13.1).

The limiter sits inside `require` after authentication and before any SQL, so
the 429 fires with no DB rows: the probed calls carry a valid-shaped token for
a user that exists nowhere, and the two under-limit calls fail authorization
(403) while the over-limit call is rejected (429) before the DB session opens.
"""

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.identity.tokens import create_access_token


@pytest.fixture
async def client(monkeypatch):
    from app.platform.config import Settings
    from app.platform import throttling

    # Real limits, small enough to hit in three calls; the conftest's 0s
    # (suite-wide disable) are overridden per-test here.
    settings = Settings(user_rate_limit_per_window=2, sensitive_rate_limit_per_window=1)
    monkeypatch.setattr(throttling, "get_settings", lambda: settings)

    from app.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def bearer() -> str:
    user_id, school_id, session_id = uuid4(), uuid4(), uuid4()
    token, _ = create_access_token(
        user_id=user_id, school_id=school_id, token_version=1, session_id=session_id
    )
    return f"Bearer {token}"


class TestUserRateLimit:
    async def test_over_limit_returns_429(self, client: AsyncClient, bearer: str) -> None:
        headers = {"Authorization": bearer}
        seen = [  # noqa: F841 - the first two calls consume the budget
            (await client.get("/api/v1/auth/users/me", headers=headers)).status_code
            for _ in range(2)
        ]
        r = await client.get("/api/v1/auth/users/me", headers=headers)
        assert r.status_code == 429, r.text
        assert r.json()["code"] == "RATE_LIMITED"

    async def test_problem_shape_matches_conventions(
        self, client: AsyncClient, bearer: str
    ) -> None:
        headers = {"Authorization": bearer}
        for _ in range(2):
            await client.get("/api/v1/auth/users/me", headers=headers)
        r = await client.get("/api/v1/auth/users/me", headers=headers)
        assert r.status_code == 429
        body = r.json()
        assert body["code"] == "RATE_LIMITED"
        assert body["status"] == 429
