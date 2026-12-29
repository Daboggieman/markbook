"""Idempotency helpers — direct unit tests (spec §2.5, §8).

The `platform/idempotency` module implements the Redis-backed
Idempotency-Key contract: keys stored 24 h with the stored response, a
retry replays that response, and a reused key with a different body is
rejected with 422 VALIDATION_ERROR.

Phase 8 wired the module: every POST that creates or transitions requires
the header (FastAPI-enforced, required in OpenAPI — see tests/api for the
HTTP-level contract), and the four long-running operations dedupe through
`idempotent_response`. This suite pins the module's own contract directly
with an in-memory fake Redis, the same pattern as tests/unit/test_throttling.py.
"""

import json

import pytest

from app.platform import idempotency as idem
from app.platform.errors import ProblemError


class FakeRedis:
    """Minimal async stand-in for the redis client surface idempotency uses."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.data:
            return False
        self.data[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    async def delete(self, key: str) -> None:
        self.data.pop(key, None)
        self.ttls.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch) -> FakeRedis:
    fake = FakeRedis()
    monkeypatch.setattr(idem, "get_redis", lambda: fake)
    return fake


class TestRequireKey:
    def test_missing_header_is_422_validation_error(self) -> None:
        # FastAPI rejects a missing header natively before the dependency
        # body runs; the function's own guard covers a missing value when
        # called directly.
        with pytest.raises(ProblemError) as ei:
            idem.require_idempotency_key(None)
        assert ei.value.code == "VALIDATION_ERROR"
        assert ei.value.status == 422

    def test_present_header_returned_verbatim(self) -> None:
        assert idem.require_idempotency_key("abc-123") == "abc-123"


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
        assert out == "idem:" + idem._redis_key("the-key")[len("idem:") :]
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
    async def test_first_call_runs_handler_and_stores_with_ttl(self, fake_redis: FakeRedis) -> None:
        calls = 0

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 201, {"ok": True}

        status, body = await idem.idempotent_response("k", {"a": 1}, handler)
        assert (status, body) == (201, {"ok": True})
        assert calls == 1
        assert fake_redis.data[idem._redis_key("k") + ":done"]
        assert fake_redis.ttls[idem._redis_key("k") + ":done"] == 60 * 60 * 24  # 24 h per spec §8

    async def test_replay_returns_stored_without_rerunning(self, fake_redis: FakeRedis) -> None:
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

    async def test_replay_casts_stored_status_to_int(self, fake_redis: FakeRedis) -> None:
        stored = json.dumps(
            {"fingerprint": idem._fingerprint({"a": 1}), "status": "201", "body": {"ok": True}}
        )
        fake_redis.data[idem._redis_key("k") + ":done"] = stored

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
        fake_redis.data[idem._redis_key("k") + ":done"] = "garbage{"
        calls = 0

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 200, {"ok": "fresh"}

        status, body = await idem.idempotent_response("k", {"a": 1}, handler)
        assert (status, body) == (200, {"ok": "fresh"})
        assert calls == 1

    # ---- atomicity (double-run fix) -----------------------------------------

    async def test_concurrent_duplicate_polls_and_replays_never_reruns(
        self, fake_redis: FakeRedis, monkeypatch
    ) -> None:
        # Simulate the loser of a claim race: it must NOT run the handler; it
        # waits for the winner's stored response and replays it.
        calls = 0
        winner_done = json.dumps(
            {"fingerprint": idem._fingerprint({"a": 1}), "status": 202, "body": {"ok": 1}}
        )
        monkeypatch.setattr(idem, "_POLL_ATTEMPTS", 1)
        monkeypatch.setattr(idem, "_sleep", lambda _: None)  # instant
        fake_redis.data[idem._redis_key("k") + ":claim"] = "1"  # another request holds it
        fake_redis.data[idem._redis_key("k") + ":done"] = winner_done

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 202, {"ok": 2}

        status, body = await idem.idempotent_response("k", {"a": 1}, handler)
        assert (status, body) == (202, {"ok": 1})  # the winner's stored response
        assert calls == 0  # loser never invoked the handler

    async def test_concurrent_duplicate_times_out_with_409(
        self, fake_redis: FakeRedis
    ) -> None:
        # Winner holds the claim and never settles within the poll budget.
        fake_redis.data[idem._redis_key("k") + ":claim"] = "1"
        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr(idem, "_POLL_ATTEMPTS", 2)

        async def no_sleep(seconds: float) -> None:
            return None

        monkeypatch.setattr(idem, "_sleep", no_sleep)
        calls = 0

        async def handler() -> tuple[int, dict]:
            nonlocal calls
            calls += 1
            return 202, {"ok": True}

        with pytest.raises(ProblemError) as ei:
            await idem.idempotent_response("k", {"a": 1}, handler)
        assert ei.value.code == "CONFLICT"
        assert ei.value.status == 409
        assert calls == 0

    async def test_handler_error_releases_claim_so_retry_reruns(
        self, fake_redis: FakeRedis
    ) -> None:
        # A handler that raises must not leave a permanent stale claim: the
        # client's retry re-runs (a failed request is not a settled response).
        attempts = 0

        async def flaky() -> tuple[int, dict]:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("boom")
            return 202, {"ok": True}

        with pytest.raises(RuntimeError):
            await idem.idempotent_response("k", {"a": 1}, flaky)
        assert idem._redis_key("k") + ":claim" not in fake_redis.data  # released

        status, body = await idem.idempotent_response("k", {"a": 1}, flaky)
        assert (status, body) == (202, {"ok": True})
        assert attempts == 2  # the retry actually ran (not silently replayed)
