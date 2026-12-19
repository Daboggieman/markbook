# Runbook — Rerun a failed processing job

Document and grading jobs (report cards, transcripts, import scores, result
processing) run in the worker via arq. A failed job keeps its row in the
`jobs` table with its error; a rerun re-enqueues the same work (the jobs are
idempotent by design — processing runs settle once, document renders are
versioned).

## Find the failed job

```bash
# From the API's database (as the app or ops role):
SELECT id, type, status, error, created_at
FROM jobs
WHERE status IN ('failed', 'processing')
ORDER BY created_at DESC
LIMIT 20;
```

Or the API: `GET /api/v1/jobs/{id}` (scoped, permission-gated).

## Rerun it

The re-enqueue path (as documented in the Phase 6 E2E runbook — restarting
the worker mid-walk strands in-flight arq jobs; the row stays queued):

```python
# From apps/api, with the venv:
import asyncio
from app.platform.job_queue import enqueue_job

async def main():
    await enqueue_job("<job_id>", "<job_type>")   # e.g. "report_cards"

asyncio.run(main())
```

Then ensure EXACTLY ONE worker process is running (orphaned workers silently
consume arq messages and settle nothing — `pkill -f worker.py` first):

```bash
cd apps/api
../worker/worker.py &   # one worker only
```

## Job types and their idempotency

| Type | Idempotency mechanism | Rerun effect |
| --- | --- | --- |
| `report_cards` | `_version_and_store` pins (stream, version) with a `pg_advisory_xact_lock`; re-rendering the same stream is a no-op or a new version only if the source changed | Safe |
| `transcripts` | Same stream/version mechanism | Safe |
| `import_scores` | Per-row partial success recorded in the job's result; rerun re-imports (cells with the same `base_version` resolve) | Safe |
| `process_results` | Runs settle once (`apply_run` idempotent on already-settled runs) | Safe |

## When the worker is dead

- Symptom: jobs stay `queued` forever (the Phase 6 E2E found the outbox
  dispatcher missing; it now exists — `platform/outbox.py:
  dispatch_outbox_batch`, run by the worker).
- Check: `docker compose -f infra/compose.dev.yml ps` for the worker
  container, or the process list for `worker.py`.
- Restart the worker; stranded queued rows are consumed automatically
  (arq picks them up by id).

## Alert

Failed jobs should alert (spec §15: alerts on failed jobs) — the metric is
`jobs_failed_total` in the observability layer; the alert threshold is any
failed job in a 5-minute window.
