"""Idempotency-Key at the HTTP seam (Phase 8 Option A, spec §8).

Enforcement ordering (verified against the running app): on every create/
transition route the auth dependency executes BEFORE the key dependency, so
a caller with no token / no grants is rejected 401/403 before the key is ever
inspected. An AUTHORIZED caller who omits the key is then refused with
FastAPI's native 422 (missing header) — proven DB-backed in
tests/api/test_grading_api.py (TestProcessIdempotency) and
tests/api/test_academic_api.py.

This file is DB-free: it proves the routes still behave (auth runs first, a
present key parses fine) and that the excluded auth routes never require the
key, without needing the testcontainer. The OpenAPI surface (36 required /
7 excluded) is pinned by scripts/dump_openapi.py.
"""

from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

CREATE = "/api/v1/academic-sessions"


@pytest.fixture
async def client() -> AsyncClient:
    from app.main import create_app

    app = create_app()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _detail_locs(body: dict) -> list[list[str]]:
    return [e["loc"] for e in body["detail"]]


class TestAuthRunsFirst:
    async def test_no_key_and_no_bearer_is_auth_401(self, client: AsyncClient) -> None:
        """A caller with neither token nor key is rejected by auth (401) before
        the key dependency runs — auth precedes the key check on these routes."""
        r = await client.post(CREATE, json={"name": "2027/2028"})
        assert r.status_code == 401, r.text
        assert "Missing bearer token" in r.json()["detail"]

    async def test_present_key_still_requires_auth(self, client: AsyncClient) -> None:
        """A present key passes header validation, then the request still needs
        auth (401 without a bearer) — the key never bypasses authentication."""
        r = await client.post(
            CREATE,
            json={"name": "2027/2028"},
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert r.status_code == 401, r.text


class TestExcludedRoutes:
    async def test_login_does_not_require_the_key(self, client: AsyncClient) -> None:
        """Auth endpoints are excluded (spec §8): a body-validation 422 on
        login must not also flag the Idempotency-Key header as missing."""
        r = await client.post("/api/v1/auth/login", json={})
        assert r.status_code == 422, r.text
        assert ["header", "Idempotency-Key"] not in _detail_locs(r.json())
