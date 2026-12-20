"""Idempotency helpers — direct unit tests (spec §2.5, §8).

The `platform/idempotency` module implements the Redis-backed
Idempotency-Key contract: keys stored 24 h with the stored response, a
retry replays that response, and a reused key with a different body is
rejected with 422 VALIDATION_ERROR.

Nothing in the routers calls these helpers today (recorded as an open
decision in docs/handover_docs/09-phase-acceptance.md) — the only
exercised idempotency path is the durable sync_operations dedupe. This
suite pins the module's documented contract directly with an in-memory
fake Redis, the same pattern as tests/unit/test_throttling.py, so the
contract is proven whether the module is later wired or removed.
"""

import json

import pytest
from fastapi import Request

from app.platform import idempotency as idem
from app.platform.errors import ProblemError


class FakeRedis:
    """Minimal async stand-in for the redis client surface idempotency uses."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str, *, ex: int | None = None) -> None:
        self.data[key] = value
        if ex is not None:
            self.ttls[key] = ex


@pytest.fixture
def fake_redis(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(idem, "get_redis", lambda: fake)
    return fake


def _request() -> Request:
    return Request({"type": "http", "headers": [], "method": "GET", "path": "/", "query_string": b""})


def _request_with_key(key: str) -> Request:
    return Request(
        {
            "type": "http",
            "headers": [("idempotency-key".encode(), key.encode())],
            "method": "GET",
            "path": "/",
            "query_string": b"",
        }
    )


class TestRequireKey:
    async def test_missing_header_is_422_validation_error(self) -> None:
        with pytest.raises(ProblemError) as ei:
            idem.require_idempotency_key(_request())
        assert ei.value.code == "VALIDATION_ERROR"
        assert ei.value.status == 422

    async def test_present_header_returned_verbatim(self) -> None:
        assert idem.require_idempotency_key(_request_with_key("abc-123")) == "abc-123"


class TestFingerprint:
    def test_deterministic_across_key_order(self) -> None:
        a = {"a": 1, "b": [2, 3], "c": {"d": "x"}}
        b = {"c": {"d": "x"}, "b": [2, 3], "a": 1}
        assert idem._fingerprint(a) == idem._fingerprint(b)

    def test_different_payload_differs(self) -> None:
        assert idem._fingerprint({"a": 1}) != idem._fingerprint({"a": 2})

    def test_is_sha256_hex(self) -> None:
        digest = idem._fingerprint({"a": 1})
        assert len(digest) == 64
        int(digest, 16)  # hex, no exception

    def test_falls_back_to_str_for_non_json_values(self) -> None:
        # default=str keeps e.g. UUIDs serializable; determinism across
        # equal-but-distinct objects is not the point — no exception is.
        digest = idem._fingerprint({"when": IDENTIFIABLE})
        assert isinstance(digest, str) and len(digest) == 64


class IDENTIFIABLE:  # noqa: N801 - opaque stand-in for a non-JSON value
    def __str__(self) -> str:
        return "obj-1"


class TestRedisKey:
    def test_is_hashed_and_prefixed(self) -> None:
        out = idem._redis_key("the-key")
        assert out.startswith("idem:")
        assert out == "idem:" + idem._redis_key("the-key")[len("idem:"):]
        assert out != "idem:the-key"  # never the raw key

    def test_deterministic(self) -> None:
        assert idem._redis_key("k") == idem._redis_key("k")
        assert idem._redis_key("k") != idem._redis_key("k2")


class TestParseStored:
    def test_invalid_json_returns_none(self) -> None:
        assert idem._parse_stored("not json{") is None

    def test_non_dict_json_returns_none(self) -> None:
        assert idem._parse_stored("[1,2]") is None

    def test_valid_dict_returned(self) -> None:
        assert idem._parse_stored('{"a": 1}') == {"a": 1}


class TestIdempotentResponse:
    async def test_first_call_runs_handler_and_stores_with_ttl(
        self, fake_redis: FakeRedis
    ) -> None:
        calls = 0

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 201, {"ok": True}

        status, body = await idem.idempotent_response("k", {"a": 1}, handler)
        assert (status, body) == (201, {"ok": True})
        assert calls == 1
        redis_key = idem._redis_key("k")
        assert fake_redis.data[redis_key]
        assert fake_redis.ttls[redis_key] == 60 * 60 * 24  # 24 h per spec §8

    async def test_replay_returns_stored_without_rerunning(
        self, fake_redis: FakeRedis
    ) -> None:
        calls = 0

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 201, {"ok": True}

        first = await idem.idempotent_response("k", {"a": 1}, handler)
        second = await idem.idempotent_response("k", {"a": 1}, handler)
        assert first == second == (201, {"ok": True})
        assert calls == 1  # the replay never ran the handler

    async def test_same_key_different_body_is_422_and_handler_not_run(
        self, fake_redis: FakeRedis
    ) -> None:
        calls = 0

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 201, {"ok": True}

        await idem.idempotent_response("k", {"a": 1}, handler)
        with pytest.raises(ProblemError) as ei:
            await idem.idempotent_response("k", {"a": 2}, handler)
        assert ei.value.code == "VALIDATION_ERROR"
        assert ei.value.status == 422
        assert calls == 1

    async def test_replay_casts_stored_status_to_int(
        self, fake_redis: FakeRedis
    ) -> None:
        stored = json.dumps({"fingerprint": idem._fingerprint({"a": 1}),
                             "status": "201", "body": {"ok": True}})
        fake_redis.data[idem._redis_key("k")] = stored

        async def handler() -> tuple[int, dict]:
            raise AssertionError("handler must not run on replay")

        status, body = await idem.idempotent_response("k", {"a": 1}, handler)
        assert status == 201 and isinstance(status, int)
        assert body == {"ok": True}

    async def test_corrupt_stored_value_falls_through_to_handler(
        self, fake_redis: FakeRedis
    ) -> None:
        # A stored value that fails to parse must not 500 the retry: the
        # module treats it as absent and re-runs the handler.
        fake_redis.data[idem._redis_key("k")] = "garbage{"
        calls = 0

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 200, {"ok": "fresh"}

        status, body = await idem.idempotent_response("k", {"a": 1}, handler)
        assert (status, body) == (200, {"ok": "fresh"})
        assert calls == 1
