# Markbook — Production deployment (compose)

Single-host production posture for the pilot (stage 0 in the spec's scaling
table): one API instance, one worker, managed-or-docker Postgres, S3 storage.
TLS terminates in front (Caddy here, or a cloud LB).

Files: `compose.prod.yml` (this dir). Prereqs: the images built
(`infra/api.Dockerfile`, `infra/worker.Dockerfile`), `.env.prod` from
`.env.example` with REAL values.

## Before first start

1. `MARKBOOK_ENVIRONMENT=prod`, real `MARKBOOK_JWT_SECRET` (32+ random bytes),
   the prod `MARKBOOK_DATABASE_URL` (the app role, NOT a superuser).
2. `MARKBOOK_STORAGE_BACKEND=s3` + the bucket/keys (the FS backend is dev-only).
3. Postgres: the app role gets RLS-scoped access only; migrations run as
   `markbook_ops` (release step, never the app role — spec §5).
4. `docker compose -f compose.prod.yml up -d` then the release migrations:
   `docker compose -f compose.prod.yml run --rm migrate`.

## Release procedure (every deploy)

1. Build + push the images (tagged by git SHA).
2. `run --rm migrate` (alembic upgrade head as the ops role) — BEFORE the
   new instances take traffic (spec §15; expand-migrate-contract).
3. Rolling restart: `up -d api worker` (compose recreates one at a time).
4. Smoke: `/health`, one login, one sheet render, one document job, one sync
   push from a registered device.

## The pilot's scaling facts (from the load test, 2026-12-08)

- One API instance ≈ 25 write-rps (CPU-bound). A pilot school peaks at
  1–2 write-rps. Headroom > 10×.
- The per-school audit-chain lock serializes audit appends per school
  (by design, tamper evidence) — the explicit ceiling is per-school, and
  the pilot IS one school.
- Scale OUT (more instances) when a second school goes live (stage 1-3).

## Observability (the §15 list, wired where)

- Structured JSON logs with request ids: ✓ (platform/logging).
- Metrics/alerts: `/metrics` Prometheus endpoint (spec §15: latency, error
  rate, queue depth, job duration, sync conflict rate; platform/metrics +
  the HTTP middleware) is live in the API; alerts on failed jobs
  (`jobs.status='failed'`), audit chain break (`verify_chain` cron),
  backup failure, elevated 5xx. The staging soak validates the wire-up and
  the alert targets at pilot scale.
