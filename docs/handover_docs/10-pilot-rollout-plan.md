# Pilot rollout plan — Markbook Phase 8

The pilot: ONE school, one term's reporting cycle, real students. The
success bar (the exit criteria): "pilot checklist signed off" — this
document IS the checklist; each line gets initialed by its owner.

## Pre-pilot gates (all before the school sees anything)

| # | Gate | Evidence | Owner |
| --- | --- | --- | --- |
| 1 | Security review signed (threat model walked, no criticals open) | `docs/threat-model.md` — verdict block | Claude + the user |
| 2 | Restore drill succeeded, RTO/RPO recorded | `infra/runbooks/restore-from-backup.md` drill table | Claude |
| 3 | Load targets met ON STAGING HARDWARE | `infra/load/RESULTS.md` + the staging re-run (the dev-box run measured the ceiling; the 500-teacher shape needs a multi-core runner + 2 instances) | Claude (staging), the user signs |
| 4 | Backup schedule live (daily full + WAL/PITR) with failure alerting | the provider's console + one test alert | the user |
| 5 | Runbooks read + walked once by the person on call | the five `infra/runbooks/*.md` | the user |
| 6 | TLS + HSTS live; security headers verified in prod | `curl -I` output in the deployment log | Claude |
| 7 | Secret scanning: pre-commit hook or CI job | the CI's pip-audit + npm audit; gitleaks as the stretch | Claude |
| 8 | Desktop encryption at rest: ADR 006 closed (SQLCipher/stronghold) or re-affirmed as accepted risk with the school's written acknowledgment | ADR 006 + the ack | the user decides |
| 9 | The retention policy decision from the school (how long to keep documents/results) → then wire `retention.cleanup` | the school's written policy | the school |
| 10 | Staging soak: a full term cycle (entry→submit→review→approve→lock→publish→correct→re-print) run 3× on staging with anonymised data | the soak log | Claude |

## Pilot rollout (the school)

1. **Onboarding data**: the school's real classes/subjects/staff enter
   through the UI (never seed prod with real data through scripts — spec §15).
   Students: import CSV or manual entry; the duplicate check guards re-entry.
2. **Staff accounts**: each teacher registers; MFA enrolment REQUIRED before
   their first submit (enforce by policy, verify in the audit trail).
3. **The first week**: score entry only. Watch: sync conflicts, queue depth,
   job failures. The on-call runbook: rerun-failed-job.
4. **Mid-cycle**: the first review→approve cycle with the deputy. Watch:
   step-up flows, lock behavior.
5. **The first publication**: report cards render, the school reviews PDFs,
   publish with MFA. The correction path gets exercised ONCE deliberately.
6. **Weekly**: the restore drill (a quick one — dump→restore→counts) during
   the first month.
7. **The exit review**: the school signs the checklist; the lessons land in
   the handover docs.

## Rollback / abort criteria (decided BEFORE the pilot starts)

- Any data-integrity incident (a score or document differing from its audit
  trail) → freeze writes (revoke the school's staff sessions via
  token_version), restore from the last known-good backup, post-mortem.
- The pilot school's data lives in ITS school_id — a catastrophic pilot
  abort removes the data by archiving, never by deletion (§3: no hard
  deletes for academic data).

## What the pilot deliberately does NOT include

- Multi-school tenancy beyond the schema (stage 3, later).
- Guardian/portal features (out of scope, spec §1).
- Dashboards wired to the metrics endpoint. The `/metrics` endpoint itself
  IS built (Phase 8, spec §15: latency, error rate, queue depth, job
  duration, sync conflict rate — see `tests/api/test_metrics.py`); it
  scrapes live in staging. The pilot just doesn't require a dashboard UI on
  top of it — the logs + the DB queries cover a one-school pilot.
