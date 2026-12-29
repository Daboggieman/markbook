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

    The alert lands in the universal system: a `system_alerts` row per
    broken school (item 5) the operator's console surfaces, plus a monotonic
    Prometheus counter for paging. The job is read-only and idempotent, so
    arq re-runs and manual re-enqueues are safe. A school with
    no events verifies trivially (empty chain = ok)."""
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
    broken_schools: list[tuple[Any, int, list[str]]] = []
    for school_id in school_ids:
        async with maker() as session:
            ok, errors = await verify_school_chain(session, school_id)
        if ok:
            log.info("audit_chain_ok", school_id=str(school_id))
        else:
            broken += 1
            metrics.audit_chain_breaks.inc()
            broken_schools.append((school_id, len(errors), errors))
            log.error(
                "audit_chain_break",
                school_id=str(school_id),
                error_count=len(errors),
                errors=errors,
            )

    # Owner ruling 2026-12-29 (item 5): the alert goes to the UNIVERSAL
    # system with details, not just a log line — the operator's console
    # (`system_alerts`) is the transport. One alert per broken school, still
    # after a full pass (idempotent: repeated jobs only re-record a repeat
    # break; the job's own dedup cost is trivial at this scale).
    if broken_schools:
        from app.system.service import SystemService

        async with maker() as session:
            service = SystemService(session)
            for school_id, error_count, errors in broken_schools:
                await service.record_alert(
                    school_id=school_id,
                    severity="critical",
                    code="audit.chain_break",
                    details={
                        "error_count": error_count,
                        "errors": errors,
                        "job": "audit.verify_chains",
                    },
                )
            await session.commit()

    log.info("audit_verify_pass_done", schools=len(school_ids), broken=broken)
