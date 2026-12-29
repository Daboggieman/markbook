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

    A broken chain bumps a monotonic Prometheus counter (`audit_chain_breaks`)
    for paging/scraping and logs the school with its errors. The break is
    also shipped to the universal governing system (markbook-throne) as an
    outbound webhook when a throne URL is configured — see the Part-B bridge
    in this module. The job is read-only and idempotent, so arq re-runs and
    manual re-enqueues are safe. A school with no events verifies trivially
    (empty chain = ok)."""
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

    await _ship_to_throne(broken_schools, log)

    log.info("audit_verify_pass_done", schools=len(school_ids), broken=broken)


async def _ship_to_throne(
    broken_schools: list[tuple[Any, int, list[str]]],
    log: Any,
) -> None:
    """Best-effort delivery of chain breaks to the universal system.

    The universal system is a SEPARATE project (markbook-throne) after the
    owner's extraction ruling 2026-12-29: markbook never stores throne data;
    it only reports breaks outward. If `MARKBOOK_THRONE_URL` is unset (the
    default for a standalone school install), nothing is attempted and the
    job stays purely local. Failures are logged, never raised: the metric
    and the log line are the durable record, the webhook is a convenience.
    """
    if not broken_schools:
        return
    import os

    import httpx

    url = os.environ.get("MARKBOOK_THRONE_URL", "").strip().rstrip("/")
    token = os.environ.get("MARKBOOK_THRONE_TOKEN", "").strip()
    if not url:
        log.info(
            "audit_chain_throne_unconfigured",
            broken=len(broken_schools),
        )
        return
    base = f"{url}/ingest/chain-break"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(timeout=10.0) as client:
        for school_id, error_count, errors in broken_schools:
            payload = {
                "school_id": str(school_id),
                "code": "audit.chain_break",
                "severity": "critical",
                "details": {"error_count": error_count, "errors": errors},
            }
            try:
                r = await client.post(base, json=payload, headers=headers)
                r.raise_for_status()
                log.info("audit_chain_throne_sent", school_id=str(school_id))
            except Exception as exc:  # noqa: BLE001 - delivery is best-effort
                log.error(
                    "audit_chain_throne_delivery_failed",
                    school_id=str(school_id),
                    error=str(exc),
                )
