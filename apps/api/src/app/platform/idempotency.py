"""Idempotency helpers (spec §2.5, §8).

Every POST that creates or transitions requires an Idempotency-Key header —
`require_idempotency_key` makes FastAPI enforce it and document it as a
required header in OpenAPI. The four long-running operations (result
processing, score import, report cards, transcripts) additionally store the
keyed response in Redis for 24 h, so a client retry returns the original 202
instead of re-enqueueing the job. Sync operations additionally get a durable
record (sync_operations, Phase 7).
"""

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

import redis.asyncio as aioredis
from fastapi import Header

from app.platform.config import get_settings
from app.platform.errors import CONFLICT, VALIDATION_ERROR, ProblemError

_redis: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        settings = get_settings()
        _redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    return _redis


async def close_redis() -> None:
    global _redis
    if _redis is not None:
        await _redis.aclose()
    _redis = None


def require_idempotency_key(key: str = Header(alias="Idempotency-Key")) -> str:
    """Route dependency: require the Idempotency-Key header.

    Declaring the header here (instead of reading ``request.headers``) makes
    FastAPI mark it ``required: true`` in OpenAPI, so generated clients
    enforce it. FastAPI rejects a missing header with its native 422 before
    this body runs; the guard below only covers direct (unit-test) calls.
    """
    if not key:
        raise ProblemError(
            VALIDATION_ERROR,
            "Idempotency-Key header is required for this operation",
        )
    return key


def _fingerprint(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _redis_key(key: str) -> str:
    return f"idem:{hashlib.sha256(key.encode('utf-8')).hexdigest()}"


def _parse_stored(raw: str) -> dict[str, Any] | None:
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


async def idempotent_response(
    key: str,
    payload: Any,
    handler: Callable[[], Awaitable[tuple[int, dict[str, Any]]]],
) -> tuple[int, dict[str, Any]]:
    """Run `handler` once per idempotency key; replays return the stored response.

    `handler` is an async callable taking no args, returning (status_code, body_dict).
    A reused key with a different body is rejected rather than silently replayed.

    Concurrency: the run is guarded by an atomic `SET ... NX` claim, so two
    simultaneous requests with the same key cannot both invoke the handler —
    the loser polls for the winner's stored response and replays it (or raises
    409 if the winner is still running after the poll budget). A handler that
    raises releases its claim, so the client's retry re-runs against the
    reverted transaction (a failed request is not a settled response).
    """
    r = get_redis()
    settings = get_settings()
    claim_key = f"{_redis_key(key)}:claim"
    done_key = f"{_redis_key(key)}:done"
    fingerprint = _fingerprint(payload)

    async def replay_or_none(raw: str) -> tuple[int, dict[str, Any]] | None:
        """Return the stored (status, body) for a matching fingerprint, or
        None when the record is corrupt/absent (old contract: re-run)."""
        stored = _parse_stored(raw)
        if stored is None:
            return None
        if stored.get("fingerprint") != fingerprint:
            raise ProblemError(
                VALIDATION_ERROR,
                "Idempotency-Key was already used with a different request body",
                status=422,
            )
        return int(stored["status"]), stored["body"]

    stored_raw = await r.get(done_key)
    if stored_raw is not None:
        settled = await replay_or_none(stored_raw)
        if settled is not None:
            return settled

    claimed = await r.set(claim_key, "1", nx=True, ex=settings.idempotency_key_ttl_seconds)
    if claimed:
        try:
            status, body = await handler()
        except Exception:
            await r.delete(claim_key)  # release — a retry may re-attempt
            raise
        await r.set(
            done_key,
            json.dumps({"fingerprint": fingerprint, "status": status, "body": body}, default=str),
            ex=settings.idempotency_key_ttl_seconds,
        )
        await r.delete(claim_key)
        return status, body

    # Another request holds the claim. Wait (bounded) for its stored response,
    # then replay it — never run the handler twice (the double-run fix).
    for _ in range(_POLL_ATTEMPTS):
        await _sleep(_POLL_SLEEP_SECONDS)
        settled_raw = await r.get(done_key)
        if settled_raw is not None:
            settled = await replay_or_none(settled_raw)
            if settled is not None:
                return settled
    raise ProblemError(
        CONFLICT,
        "This request is already being processed; retry in a moment",
        status=409,
    )


_POLL_ATTEMPTS = 20
_POLL_SLEEP_SECONDS = 0.1


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)
