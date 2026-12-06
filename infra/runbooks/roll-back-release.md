# Runbook — Roll back a release

Per spec §15: rolling deploys, migrations follow expand-migrate-contract.
Rollback is the release's inverse; a bad release is usually code, not schema.

## Decision: code rollback vs forward-fix

- **Schema mismatch is the trap.** If release N's migrations ran (expand) and
  release N-1's code cannot read release N's schema, a pure code rollback is
  WRONG. Check `alembic_version` first:
  `SELECT version_num FROM alembic_version;`
- If the version is N's head and N-1's code predates that migration:
  roll the SCHEMA back first (downgrade) or forward-fix the code — never
  ship N-1 code against N schema.

## Code-only rollback (no new migrations, the common case)

1. Redeploy release N-1's image (the container registry keeps every tagged
   release; the tag is the git SHA). Rolling, one instance at a time.
2. Verify `/health` + the failing surface manually.
3. The audit trail and jobs tables are untouched — nothing to reconcile.

## With schema involved (release N migrated)

1. **Stop the rollforward**: scale the API to one instance (or take it out of
   the LB rotation) — no new writes against N's schema.
2. **Downgrade the schema** to N-1's head:
   `alembic downgrade <N-1_head>` — this runs N's `downgrade()` functions.
   Markbook's migrations are expand-migrate-contract: the expand migrations
   are additive (new columns nullable, new tables) and their downgrades drop
   only release-N objects. If a downgrade is NOT safe (it would drop data —
   e.g. `sync_operations` rows from the window), STOP and forward-fix
   instead.
3. Redeploy N-1's image.
4. Verify `/health` + the affected surface + one document render + one sync
   push.
5. **Data written under N and dropped by the downgrade is lost** — record
   what the window was (from the audit trail) before downgrading.

## After any rollback

- Post-mortem: the release's diff vs N-1, the failing signal (5xx, job
  failures, audit chain break), and the forward-fix plan.
- The restore drill runs before the next release (spec §13.1: before each
  major release).
