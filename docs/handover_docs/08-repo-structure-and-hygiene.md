# Repo structure and hygiene

The monorepo layout is in [`../build_docs/07-repo-structure.md`](../build_docs/07-repo-structure.md).
This file records hygiene rules — what is tracked, what is never committed, how ADRs are
numbered.

## The ADR process

- ADRs live in `docs/adr/`, numbered `NNN-slug.md` starting at `001`.
- Phase 0 delivers ADRs 001–005 (the D1–D10 decisions that need one: monolith vs services, the
  outbox, the job queue library, PDF generation, the sync protocol).
- ADRs are immutable once accepted. To reverse one, write a new ADR that supersedes it, and
  update the old one's status to `superseded by NNN`.
- Rule 13 in [`../build_docs/10-coding-agent-rules.md`](../build_docs/10-coding-agent-rules.md):
  record non-trivial decisions as ADRs. Rule 12: features outside initial scope require an ADR.

### ADR template

```markdown
# ADR NNN: <title>

Status: proposed | accepted | superseded by ADR NNN
Date: YYYY-MM-DD

## Context
What forces are in play.

## Decision
What was decided.

## Consequences
What this makes easy, what it makes hard, what it rules out.
```

In practice the later ADRs (005, 006) open with a `Decides:` line naming the open decision
or spec clause they close instead of a `Status:` header — either form is fine; what matters
is the decision, date, and the forces.

## Environment variables

Secrets come from the environment, never the repo. The `.env.example` file lists every variable
the app reads, with placeholder values. `.env` is gitignored. No exceptions, including for
local development.

All app settings are `MARKBOOK_`-prefixed (pydantic-settings, `app/platform/config.py` —
`database_url` ← `MARKBOOK_DATABASE_URL`, etc.). The dev defaults live in
`infra/compose.dev.yml` and the seed scripts; they are dev-only by design, not secrets.

| Variable | Purpose |
| --- | --- |
| `MARKBOOK_DATABASE_URL` | Postgres connection string (app role, non-superuser) |
| `MARKBOOK_DATABASE_MIGRATION_URL` | Migration/ops role — separate from the app role (spec §5) |
| `MARKBOOK_REDIS_URL` | Redis connection |
| `MARKBOOK_STORAGE_BACKEND` | `s3` (prod default) or `fs` (dev — MinIO is undistributable, ADR in 09's Phase 6 notes) |
| `MARKBOOK_STORAGE_DIR` | The `fs` backend's write directory (`apps/api/data/storage/`) |
| `MARKBOOK_S3_ENDPOINT`, `MARKBOOK_S3_BUCKET`, `MARKBOOK_S3_ACCESS_KEY`, `MARKBOOK_S3_SECRET_KEY` | Object storage (when backend is `s3`) |
| `MARKBOOK_JWT_SECRET` | Access-token signing key (rotate for any shared/staging deploy) |
| `MARKBOOK_LOG_LEVEL`, `MARKBOOK_LOG_FORMAT` | Logging |

Argon2id tuning is env-configurable as three separate settings
(`MARKBOOK_ARGON2ID_TIME_COST` / `_MEMORY_COST` / `_PARALLELISM`), not one `ARGON2ID_PARAMS`
string from the original plan. `SCHOOL_ID` was never an env setting — seeding takes the
school from `scripts/seed_dev_admin.py`.

## Import-linter

The module dependency rule is enforced by import-linter in CI. The contract file lives at
`apps/api/contracts.ini` (Phase 0). A CI red on a boundary violation is a stop, not a warning —
fix the boundary, do not weaken the contract.

## Git hygiene

- Do not commit generated files: `packages/api-client/` is generated but **is** committed, so
  that a stale client is visible in review rather than silently regenerated at build time.
- Do not commit `.env`, `*.sqlite`, `*.db`, `dist/`, `node_modules/`, `.venv/`, the Rust
  build tree (`apps/desktop/src-tauri/target/`), or Playwright run artifacts
  (`apps/web/test-results/`, `apps/web/playwright-report/`). The root `.gitignore` owns the
  full list. Committed exceptions: `packages/api-client/`, the Tauri icon set and
  `gen/schemas/` (regenerable but reviewed like the client), `apps/api/data/` is NOT
  committed (local FS storage).
- **One branch per phase.** The working branch is named for the phase
  (e.g. `markbook_phase_0`), branched from `master` for Phase 0 and from the previous phase's
  branch after that. Record it in [`01-current-state.md`](01-current-state.md) when a phase
  starts. Never work directly on `master`. The user commits and pushes outside these sessions.

## Clean-DB migration check

Phase exit criteria include `alembic upgrade head` on a clean DB. This is not a formality —
it catches migrations that depend on state left behind by a previous migration's data. Run it
against an empty database, not the dev database.
