# Runbook — Restore from backup (drilled 2026-12-04)

**RTO/RPO, measured in the Phase 8 drill** (dev DB, 415 KB custom-format dump):

- **RTO ≈ 10 s** for a dev-scale DB (6 s container start + 1.94 s `pg_restore` + ~2 s
  verification). Prod-scale (GBs) scales with size; budget minutes, test before each
  major release (spec §13.1: quarterly minimum, plus before each release).
- **RPO ≤ 24 h** with the daily-full policy; near-zero with continuous WAL PITR on the
  managed Postgres (spec §15). This drill is the point-in-time snapshot path.

## The sequence (exactly as drilled)

```bash
# 1. DUMP (from the running postgres container)
docker exec infra-postgres-1 pg_dump -U markbook_app -d markbook -Fc -f /tmp/markbook-drill.dump
docker cp infra-postgres-1:/tmp/markbook-drill.dump /tmp/markbook-drill.dump

# 2. FRESH INSTANCE (a throwaway container, not the running one)
docker run -d --name drill-restore -e POSTGRES_PASSWORD=test -e POSTGRES_DB=markbook \
  -p 5599:5432 postgres:17-alpine
sleep 6   # wait for the healthcheck to pass

# 3. THE APP ROLE FIRST — the dump's objects are owned by markbook_app; a
#    --no-owner restore into a database without the role fails with
#    "role markbook_app does not exist" (hit in the drill; create the role
#    BEFORE the first restore attempt)
docker exec drill-restore psql -U postgres -d markbook -c \
  "CREATE ROLE markbook_app LOGIN PASSWORD 'restored'; GRANT ALL ON SCHEMA public TO markbook_app;"

# 4. RESTORE (clean; if a prior attempt created objects, drop the schema first)
docker exec drill-restore psql -U postgres -d markbook -c \
  "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
docker exec -i drill-restore pg_restore -U postgres -d markbook --no-owner --exit-on-error \
  < /tmp/markbook-drill.dump

# 5. VERIFY (all four must match the source)
docker exec drill-restore psql -U postgres -d markbook -t -c \
  "SELECT version_num FROM alembic_version;"           # schema complete to head (0007)
docker exec drill-restore psql -U postgres -d markbook -t -c \
  "SELECT count(*) FROM users; SELECT count(*) FROM scores;
   SELECT count(*) FROM audit_events;"                 # row counts match the source
```

## Drill record (2026-12-04)

| Step | Result |
| --- | --- |
| Dump (custom format) | 415,060 bytes, ~2 s |
| Restore into a fresh postgres:17-alpine | **1.94 s, rc=0 with `--exit-on-error`** |
| `alembic_version` | `0007_sync_operations` (complete to head) |
| Row counts (users / scores / audit_events) | 3 / 546 / 310 — match the source |
| First-attempt failure mode | role missing before restore (documented above; fix in step 3) |

## Prod notes

- On managed Postgres with PITR, restore is provider-side (point-in-time to a
  timestamp); the drill's sequence is for self-hosted/container deployments and
  for verifying a manual dump is restorable.
- Backup encryption (§13.1): the dump leaves the container through the named
  volume/host path; encrypt at rest on the backup target (the managed provider
  encrypts snapshots by default).
- Run the drill: quarterly, and before each major release.
