"""Markbook worker entrypoint (spec §12, decisions D4/D6).

Same codebase as the API, started with a different entrypoint. Jobs are
Redis-backed via Arq (default, ADR 003); job status is durably recorded in
the `jobs` table so it survives Redis loss.

Run locally:  python apps/worker/worker.py
Run in docker: compose service `worker`.
"""

import asyncio
from collections.abc import Callable
from typing import Any

from app.platform.config import get_settings
from app.platform.job_queue import redis_settings_from_url
from app.platform.logging import configure_logging, get_logger


async def startup(ctx: dict[str, Any]) -> None:
    configure_logging(level=get_settings().log_level, fmt=get_settings().log_format)
    log = get_logger("worker")
    log.info("worker_started")
    # The outbox dispatcher: the transition document jobs' only bridge to arq
    # (the routes that enqueue directly do fine; publish/correct put the job
    # row + a results.published event in the transaction, and THIS loop
    # forwards them). Without it those jobs strand queued forever.
    ctx["outbox_task"] = asyncio.create_task(_dispatch_outbox_forever())


async def shutdown(ctx: dict[str, Any]) -> None:
    task = ctx.get("outbox_task")
    if task is not None:
        task.cancel()
    log = get_logger("worker")
    log.info("worker_stopped")


async def _relay_event(topic: str, payload: dict[str, Any]) -> None:
    """Forward one outbox event. results.published carries the document
    job's id — enqueue it on arq; the job's settle guard makes duplicate
    deliveries no-ops. Other topics have no subscribers yet at launch."""
    from app.platform.job_queue import enqueue_job
    from app.platform.logging import get_logger
    from app.platform.outbox import TOPIC_RESULTS_PUBLISHED

    log = get_logger("outbox")
    if topic == TOPIC_RESULTS_PUBLISHED and payload.get("job_id"):
        ok = await enqueue_job(payload["job_id"], "report_cards")
        if not ok:
            log.warning("outbox_relay_unreachable", topic=topic, job_id=payload["job_id"])
            raise RuntimeError("redis unreachable — event stays undispatched for retry")
        return
    log.info("outbox_event_no_subscriber", topic=topic)


async def _dispatch_outbox_forever() -> None:
    import asyncio

    from app.platform.db import get_sessionmaker
    from app.platform.logging import get_logger
    from app.platform.outbox import dispatch_outbox_batch

    log = get_logger("outbox")
    maker = get_sessionmaker()
    while True:
        try:
            async with maker() as session:
                n = await dispatch_outbox_batch(session, _relay_event)
                if n:
                    log.info("outbox_dispatched", count=n)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("outbox_dispatch_failed")
        await asyncio.sleep(1.0)


# Job functions are registered here as they are added (Phase 2+).
# Each job is idempotent and re-runnable (spec §12).
# Import EVERY module's models BEFORE the job modules: SQLAlchemy resolves
# FKs and relationships through Base.metadata, and a job that first touches
# a mapper whose FK target was never imported dies with NoReferencedTableError
# at runtime (the first live worker boot, 2026-11-23, crashed exactly this
# way on result_processing_runs → users).
from app.academic import models as academic_models  # noqa: F401, E402
from app.access import models as access_models  # noqa: F401, E402
from app.assessment import models as assessment_models  # noqa: F401, E402
from app.assessment.jobs import import_scores  # noqa: E402  — registered below
from app.audit.jobs import verify_chains  # noqa: E402  — cron below
from app.documents.jobs import report_cards, transcripts  # noqa: E402  — registered below
from app.grading import models as grading_models  # noqa: F401, E402
from app.grading.jobs import process_results  # noqa: E402  — registered below
from app.identity import models as identity_models  # noqa: F401, E402
from app.people import models as people_models  # noqa: F401, E402
from app.platform import models as platform_models  # noqa: F401, E402  — audit events live here
from app.sync import models as sync_models  # noqa: F401, E402
from app.workflow import models as workflow_models  # noqa: F401, E402

JOB_FUNCTIONS: list[Callable[..., Any]] = [
    import_scores,
    process_results,
    report_cards,
    transcripts,
]

# The first periodic job (spec §6.6): nightly at 02:30 local — the audit
# hash-chain verifier. A chain break raises the metric + error log the job
# emits. `unique=True` (default) keeps a fleet of worker replicas from
# running the pass twice at the same minute.
from arq.cron import cron  # noqa: E402

CRON_JOBS = [
    cron(verify_chains, hour={2}, minute={30}, name="audit.verify_chains"),
]


class WorkerSettings:
    """Arq worker settings. Job functions registered here run on this process."""

    functions = JOB_FUNCTIONS
    cron_jobs = CRON_JOBS
    on_startup = startup
    on_shutdown = shutdown
    redis_settings: Any = None  # populated from config at import time (below)
    max_jobs = 10
    job_timeout = 600  # seconds
    keep_result = 3600


WorkerSettings.redis_settings = redis_settings_from_url(get_settings().redis_url)


if __name__ == "__main__":
    from arq import run_worker

    run_worker(WorkerSettings)
