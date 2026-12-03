"""Transactional outbox (spec §12, decision D5).

Domain events are inserted into `outbox_events` in the same transaction as
the state change that produced them — the guarantee a broker would otherwise
give us, without the broker. A worker dispatcher polls with
FOR UPDATE SKIP LOCKED, delivers to in-process handlers, marks dispatched.
The dispatcher is the seam where a broker plugs in later.
"""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

# Topics at launch (spec §12). Do not invent topics ad hoc; add here.
TOPIC_ASSESSMENT_STATE_CHANGED = "assessment.state_changed"
TOPIC_RESULTS_PUBLISHED = "results.published"
TOPIC_RESULTS_PROCESSED = "results.processed"  # Phase 4 — a run succeeded
TOPIC_SCORE_CHANGED = "score.changed"


async def enqueue_outbox_event(
    session: Any,  # AsyncSession; loosely typed so tests can pass a wrapper
    *,
    school_id: str,
    topic: str,
    payload: dict[str, Any],
) -> None:
    """Insert an outbox event in the caller's transaction.

    The caller must be inside the same transaction as the state change — that
    is the whole point of the transactional outbox.
    """
    await session.execute(
        text(
            """
            INSERT INTO outbox_events (id, school_id, topic, payload, created_at)
            VALUES (:id, :school_id, :topic, CAST(:payload AS JSONB), :created_at)
            """
        ).bindparams(
            id=uuid.uuid4(),
            school_id=uuid.UUID(school_id),
            topic=topic,
            payload=json.dumps(payload, default=str),
            created_at=datetime.now(UTC),
        )
    )


async def dispatch_outbox_batch(
    session: Any,
    relay: Any,  # Callable[[str, dict], Awaitable[None]]
    *,
    batch_size: int = 50,
) -> int:
    """One dispatcher pass: claim un-dispatched events with FOR UPDATE SKIP
    LOCKED, hand each to the `relay` (which forwards onward — arq for job
    topics), mark dispatched, commit.

    Relay must be idempotent: a crash between relay and mark re-delivers on
    the next pass (the transition document job's settle guard makes re-runs
    no-ops, so this is safe). Returns the batch size.
    """
    rows = (
        await session.execute(
            text(
                """
                SELECT id, school_id, topic, payload FROM outbox_events
                WHERE dispatched_at IS NULL
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED LIMIT :limit
                """
            ),
            {"limit": batch_size},
        )
    ).all()
    if not rows:
        return 0
    for event_id, _school_id, topic, payload in rows:
        await relay(topic, payload if isinstance(payload, dict) else json.loads(payload))
        await session.execute(
            text("UPDATE outbox_events SET dispatched_at = now() WHERE id = :i"),
            {"i": event_id},
        )
    await session.commit()
    return len(rows)
