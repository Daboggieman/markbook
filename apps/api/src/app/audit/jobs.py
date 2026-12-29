"""Nightly per-school audit-chain verification job (spec §6.6).

The spec names this job (`audit.verify_chain`, docs/build_docs/02-data-model.md):
"a nightly job verifies the chain; a break raises an alert." The chain —
`hash = SHA256(prev_hash || canonical_json(event))` — is meaningless if
nothing walks it, and until this job the chain was only ever verified in
tests. Wired as an arq cron in `apps/worker/worker.py`.
"""

from typing import Any

from sqlalchemy import text


async def verify_chains(ctx: dict[str, Any]) -> None:
    """One pass over every school with audit events; a broken chain alerts.

    The product has no alerting transport yet (pilot phase), so the "alert"
    is a structured error log line plus a monotonic Prometheus counter that
    alarm tooling can page on once one lands. The job is read-only and
    idempotent, so arq re-runs and manual re-enqueues are safe. A school with
    no events verifies trivially (empty chain = ok).
    """
    from app.audit.service import verify_school_chain
    from app.platform.db import get_sessionmaker
    from app.platform.logging import get_logger
    from app.platform.metrics import metrics

    log = get_logger("audit.job")
    maker = get_sessionmaker()

    async with maker() as session:
        result = await session.execute(
            text("SELECT DISTINCT school_id FROM audit_events WHERE school_id IS NOT NULL")
        )
        school_ids = [row[0] for row in result.all()]

    broken = 0
    for school_id in school_ids:
        async with maker() as session:
            ok, errors = await verify_school_chain(session, school_id)
        if ok:
            log.info("audit_chain_ok", school_id=str(school_id))
        else:
            broken += 1
            metrics.audit_chain_breaks.inc()
            log.error(
                "audit_chain_break",
                school_id=str(school_id),
                error_count=len(errors),
                errors=errors,
            )

    log.info("audit_verify_pass_done", schools=len(school_ids), broken=broken)
