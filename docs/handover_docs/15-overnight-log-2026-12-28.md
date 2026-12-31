# Overnight work log — Markbook dashboard + scan (2026-12-28 night → 2026-12-29)

> **Who this is for:** anyone new to software engineering. Every technical word is explained the
> first time it is used. The owner's brief this night: keep working until they are back on seat —
> scan files one after another, find and fix issues, log anything that needs a decision, and
> populate the dashboard (total students, pending reviews, total guardians, latest activities,
> things to review under the user type, etc.).
>
> Working branch: `markbook_phase_8`. Everything stays UNCOMMITTED — the owner commits/pushes.

## 0. Where the night started

- Branch `markbook_phase_8`; the owner's 2026-12-27 brief items A–G were already DONE (G1/G2 from
  the previous session). Docker is UP tonight (so the full API suite + E2E can run). Web vitest
  ran **90/90**; API full suite re-measured at **422 passing** (the earlier "507/507" figure was
  an overcount — corrected in the handover doc 14 and this session's memory).
- Two standing rules: never commit/push (owner does), and resolve anything that changes recorded
  answers per the rederive lock rules.

## 1. Dashboard — populated (owner's explicit ask)

**Backend** — new module `apps/api/src/app/dashboard/` (`schemas.py`, `repository.py`,
`service.py`, `router.py`) with one endpoint:

```
GET /api/v1/dashboard/summary
```

The route is `authenticated()` (no single permission covers an aggregate); the service loads the
actor's real grants and **nulls each component the actor cannot see** — exactly the old client
page's independent-degrade behaviour, but decided on the server. Fields:

| Field | Gate (permission) | Notes |
|---|---|---|
| `current_session` | `academic.view` | the school's flagged current session |
| `students_total` | `students.view` | matches the default Students list (all statuses) |
| `guardians_total` | `students.view` | new — previously uncountable via the API |
| `classes_total`, `subjects_total` | `academic.view` | |
| `assessments_total` | `assessments.view` | |
| `pending_reviews` | any of `scores.review` / `results.approve` / `results.lock` / `results.publish` / `assessments.view` | `{submitted, under_review}` |
| `things_to_review` | per-queue | `scores.review`→"ready to start review" (submitted), `results.approve`→"ready to approve" (under_review), `results.lock`→"ready to lock" (approved), `results.publish`→"ready to publish" (locked); `devices.manage`→"Devices awaiting approval" (pending) |
| `recent_activity` | `audit_logs.view` | last 10 audit events + actor `full_name`, humanised labels |

**Tests** — `tests/api/test_dashboard_api.py` (4): admin sees everything incl. queue counts and
the activity feed; a reviewer sees only the pipeline; an auditor sees only activity; a request
without a bearer is 401.

**Web** — `DashboardPage` now makes ONE summary call and renders the tiles, the pending-review
panel, the things-to-review list (links land on the right filter), and the activity feed. Each
queue link carries `?state=<state>`, and `AssessmentsPage` reads `?state=` at mount to prefill
its workflow filter (no router dependency — read once from `window.location.search`).

**Verified tonight:** API dashboard tests 4/4; full API suite 422/422 (count includes the 4 new
tests; pre-dashboard was 418); ruff / mypy clean; import-linter 4/4 KEPT; web vitest 91/91
(90 prior + dashboard net +1); tsc + `npm run build` clean; OpenAPI client regenerated
(78 paths; `api.GET("/api/v1/dashboard/summary")` typechecks).

## 2. Scan fix #1 — import-linter was RED since the G2 commit (latent, shipped)

`lint-imports --config contracts.ini` failed on `app.grading -> app.workflow`: grading's legal
service edge `app.assessment.service` reaches `app.assessment.repository`, which imported
`app.workflow.models` (ApprovalRecord, PublishedDocument) for the G2 delete-guard counts — so a
grading import chain crossed the layered `workflow-over-grading` contract. The G2 work shipped
with this red gate (the previous session ran ruff/mypy but not lint-imports).

**Fix:** the two workflow-backed counts now use raw SQL (`text()`), the same shape as the
academic delete guards; the workflow import is gone. Also added `app.dashboard.repository` to
the `no-cross-repository` forbidden list so the new persistence layer stays reachable only from
its own module. Contracts: **4 kept, 0 broken.**

## 3. Scan in progress — next modules

Reviewed clean in the 2026-12-26 log (13): sync, access, documents, grading, people, academic.
Open for this night: identity re-look vs migration 0014, assessment module internals, workflow
internals, audit/verify_chain, platform. Findings appear below as they land.

## 4. Scan fix #2 — mojibake in grading + identity docstrings (cosmetic)

`â€”` / `â†’` / `Â§` — em dashes, arrows and section signs that were UTF-8-mangled when the
files were written — sat in `grading/router.py` and `identity/router.py` docstrings and
comments (flagged in log 13 as "grading mojibake"). Restored `—`, `→`, `§` byte-correct.
Scan of the whole `apps/api/src` + `migrations` + web/mobile `src` trees now shows **zero**
residual mojibake bytes. Docstrings/comments only — no runtime impact.

## 5. Scan fix #3 — student-documents cap could be raced past (TOCTOU)

`people/service.py::upload_student_document` checks "≤ 20 documents per student" and "one
passport" then inserts — but nothing backs that rule: the student_documents table has no
constraint, so two uploads that both read `count = 19` would both insert (21 documents).
Fixed by taking a **per-student Postgres advisory lock** at the top of the upload (the same
pattern the audit chain uses for its head read): concurrent uploads to one student now
serialize inside their transactions, so the cap is exactly 20 again. New test
`test_concurrent_uploads_never_break_the_document_cap` burst-fires 25 uploads and asserts
`≤ 20` succeed and every success stored exactly one blob. People suite 21/21 green, ruff clean.

## 6. Reviewed-and-clean this night (no change needed)

- **identity vs 0014 re-look** — device-token login flow is sound end to end: bootstrap mint →
first-login mint → hash-verified logins; refresh-token reuse control, lockout and the
super-admin self-bootstrap all check out. Two notes logged below.
- **assessment** — template/gating/creation/natural-key uniqueness, guarded delete (scan
fix #1's raw-SQL counts), keyset lists all correct.
- **workflow** — transition table, scoped-transition perms, submit-resolved / not-submitter /
separation-of-duties / results-current guards all correct.
- **audit** — hash chain + advisory-lock head read + verify mirrors `write()`'s exact shape.
- **platform** — keyset pagination (both directions, PK tiebreak, DESC) and idempotency
get-then-set both sound.
- **Prior log 13's "test_workflow_api rate-draw extension uncommitted" note is STALE** — the
workflow test file is tracked and clean; nothing to commit there.

## 7. Decision items for the owner (nothing changed on these — reviewed, noted)

1. **Spec §6.6 `GET /audit-events` is missing.** The `audit_logs.view` permission and the
   tamper-evident event log both exist, but there is no read route — auditors can only see the
   dashboard's last-10 activity feed. The event log's whole purpose is review; a paged read
   endpoint (with the same `audit_logs.view` gate) is spec'd but never built. Worth confirming
   whether to add it.
2. **Identity: "fresh school" counts pending devices as "has a device".** `any_active_device`
   does not exclude `pending_approval` rows, so a school whose only non-revoked device is a
   *pending* one is not "fresh" and its first real login still needs the super-admin
   self-bootstrap branch. This is conservative on purpose (only the root can bootstrap), but the
   owner should confirm it was the intent.
3. **A revoked device identity can never come back.** `get_device_by_identity` returns the
   revoked row forever, so "Have an administrator register it again under Devices" (the error
   copy) is not actually possible — the user must present a different browser identity. If
   re-registering the same device matters (browser data cleared + token lost), we'd want a
   small re-register affordance on the Devices page.
4. **Idempotency double-run window (minor, accepted).** `idempotent_response` is read-then-set,
   not atomic, so two simultaneous requests with the same key can both run the handler once.
   Harmless at school scale (a retry after the first commit replays the stored 202).

## 8. Verification checkpoint (23:50)

API full suite **423/423** (junit-confirmed), web vitest **91/91 (18 files)**, `tsc -b` clean,
`npm run build` clean, ruff clean, import-linter **4/4 KEPT** (0 broken). (Note: tsc/vitest/build
must run from `apps/web/`, not the repo root — the root has no tsconfig and vitest misfires
there; that was a false-alarm regression while verifying from the wrong directory.)

## 9. Scan fix #4 (build) — the nightly audit-chain verifier was never built

The spec **names** this job (`audit.verify_chain`, docs/build_docs/02-data-model.md): "a nightly
job verifies the chain; a break raises an alert." The tamper-evident hash chain exists and is
locked against forking, but the verifier was **never scheduled** — `apps/worker/worker.py`
said "Periodic jobs are added when the first one ships", and nothing walks the chain except
tests. A chain nobody verifies is just an expensive log. Built it:

- **`audit/service.py`** — extracted the verification body to a module-level
  `verify_school_chain(session, school_id)`; the `AuditService.verify_chain` method now
  delegates (existing callers/tests unchanged).
- **`audit/jobs.py` (new)** — `verify_chains(ctx)`: one read-only pass over every school with
  audit events; a broken chain logs a structured error and bumps a new
  `markbook_audit_chain_breaks_total` Prometheus counter. The product has no alert transport
  yet (pilot), so "raise an alert" = error log + a counter alarm tooling can page on. Empty
  schools verify trivially.
- **`apps/worker/worker.py`** — registered the first cron:
  `cron(verify_chains, hour={2}, minute={30}, name="audit.verify_chains")` (unique=true, so a
  worker fleet won't double-run the pass).
- **`platform/metrics.py`** — added the `audit_chain_breaks` counter.
- **Tests** (`tests/unit/test_audit_chain.py`): intact chain verifies ok; an in-place payload
  edit (stored hash untouched) is flagged "tamper detected"; a school with no events verifies
  trivially; and the cron job itself bumps the alert counter **exactly once** for one broken
  school (valid chains don't count) — verified against a throwaway Postgres.

Verified: audit tests 10/10, full API suite **425/425** (junit-confirmed), ruff + mypy clean on
everything touched, worker module imports clean with `cron_jobs=['audit.verify_chains']`.

**Decision for the owner:** the verifier runs at 02:30 UTC in the worker. If the school needs a
different night window (some deployments pause the worker at night), that's a one-line cron
change. The "alert" is a log + metric until there's an alerting transport.

## 10. Files changed tonight (all UNCOMMITTED — owner commits)

| Area | Files |
|---|---|
| Dashboard (new) | `apps/api/src/app/dashboard/` (schema/repository/service/router), `tests/api/test_dashboard_api.py`, `apps/api/src/app/main.py`, `apps/api/contracts.ini`, `apps/web/src/pages/DashboardPage.tsx`, `AssessmentsPage.tsx`, `apps/web/src/index.css`, `DashboardPage.test.tsx`, regenerated `packages/api-client/` (78 paths) |
| People TOCTOU | `apps/api/src/app/people/service.py` (per-student advisory lock), `tests/api/test_people_api.py` (concurrency cap test) |
| Mojibake | `apps/api/src/app/grading/router.py`, `identity/router.py` |
| Audit nightly verifier (new) | `apps/api/src/app/audit/jobs.py`, `audit/service.py` (verify_school_chain seam), `platform/metrics.py` (alert counter), `tests/unit/test_audit_chain.py`, `apps/worker/worker.py` (first cron) |
| Docs | `docs/handover_docs/14-owner-brief-2026-12-27.md` (507→422 correction), `docs/handover_docs/15-overnight-log-2026-12-28.md` (this file) |

## 11. Scan checklist — what was reviewed and the verdict

Crossed off clean (reviewed end to end, no change needed): identity device-token flow vs
0014, assessment, workflow guards, audit chain, platform pagination + idempotency, outbox
dispatcher, documents storage seam, zero TODO/FIXME markers across api+web. Reviewed-notes-only
(logged in §7): missing `GET /audit-events`, freshness-counts-pending, revoked identity
unreusable, idempotency double-run window. FIXED: dashboard populated, import-linter red,
upload TOCTOU, docstring mojibake, missing nightly audit verifier.

---
*(This log is appended to as the night continues.)*

## 12. The overnight E2E + worker-fix saga (~00:20→00:55)

**Trigger:** re-running the Phase 6 E2E walk proved my §9 `audit.verify_chains` cron had
**broken the worker container**. Sequence of causes, each fixed in turn:

1. **Stale API on :8001** — the 31h-old compose `api` container served pre-night code
   (dashboard route was 404) and the E2E mocked nothing. Restarted (`docker compose
   restart api worker`) to load tonight's code.
2. **E2E device drift → 403** — the persisted `apps/web/e2e/.e2e-device-token` no longer
   matched the DB row. Ground truth (psql in `infra-postgres-1`): the `e2e-runner` device
   was **REVOKED** (`revoked_at` set) with a stale token hash → every login 403. Extended
   `apps/api/scripts/seed_e2e_device.py` with `--reset` (clears pending + **un-revokes** +
   clears the identity-token hash so the walk re-mints over HTTP; fixed a missing commit in
   the reset branch too).
3. **beforeAll 30s timeout** — the seed does many real-API round-trips; raised the suite
   timeout to 120s in `apps/web/playwright.config.ts` (also covers the ~40s WeasyPrint
   correction leg).
4. **ROOT CAUSE — worker ran an installed snapshot:** after the worker restart it crashed
   `ModuleNotFoundError: No module named 'app.audit.jobs'` at worker.py:90 (my new cron
   import). Diagnosis: the worker image does `pip install ".[worker]"` (regular wheel →
   `/app/src` is mounted live but **ignored**; `app` resolves from a **build-time site-packages
   snapshot**), so any **new** `app.*` module is invisible until the image is **rebuilt** —
   unlike the API container, which serves the live mounted source. Fix:
   `docker compose build worker && docker compose up -d worker`.
5. With the worker dead, saved scores' async result-processing run stayed `queued`, so the
   approve transition correctly 409'd ("requires a current successful processing run") —
   the E2E's 3 downstream tests failed on that cascade.

**Result:** after the rebuild, the full E2E walk is **4/4 green** (teacher enter+submit →
reviewer → admin approve → lock step-up (password+MFA) → publish re-auth+MFA → correction
with superseding v2 document). Worker healthy, outbox drained, `verify_chains` cron import
loads.

**Operational gotchas to carry forward:**
- **Adding/replacing any worker-side module requires a worker image rebuild** — the mount
  is decorative for imports. The API keeps live-source semantics; the worker does not.
- The nightly `audit.verify_chains` cron now actually deploys only after the next build.
- E2E device recovery is now one command: `MARKBOOK_ENVIRONMENT=dev .venv/bin/python
  scripts/seed_e2e_device.py --reset`.

**§12.1 verification checkpoint (~02:05 local):** API **425/425** (junit, 0 fail), web **91/91**
(18 files) + `tsc -b` clean, E2E **4/4** green, ruff clean (changed files), mypy src clean
(91 files), import-linter KEPT. worker.py mypy = 19 import-untyped (17 pre-existing on HEAD;
my cron lines add 2 of the same class — the file resolves `app` from the installed snapshot
under mypy and is outside the src gate).

## 13. Fix #5 — metrics scrape resilience (verified live first)

`/metrics` (spec §15) is live and renders 78 `markbook_` lines including the new
`markbook_audit_chain_breaks_total`. **Two contract violations fixed:**
- `metrics.collect_jobs` promised "never raises" but fed a raw `succeeded - _last_succeeded`
  delta into `Counter.inc()` — a jobs-table reset (env reset / migration cleanup / restore)
  between scrapes drops the cumulative totals → negative delta → `ValueError` → whole scrape
  500s. Clamped both deltas to `max(0, delta)`.
- `/metrics` called the DB gather unguarded — a DB blip 500'd the scrape defeating its
  purpose. Now `try/except` + `metrics_collect_failed` error log, still render stale
  collectors. New `tests/unit/test_metrics_collect_jobs.py` (4 tests: first-scrape baseline,
  delta-only counting, reset-clamps-no-raise, gatherer-error propagation). ruff clean.

## 14. Close-out (final figures, ~02:20 local)

The API container was restarted again so the live :8001 dev stack serves fix #5. **Final
gate, all fresh:** API **429/429** (junit, 0 fail — the +4 over 425 are the new metrics
tests), web **91/91** (18 files) + `tsc -b` clean, E2E **4/4** green, sync suite 15/15,
ruff clean, mypy src clean (91 files), import-linter **4/4 KEPT**. Full-doc outline:
§1 dashboard, §2 import-linter fix, §4 mojibake, §5 people TOCTOU, §6 reviewed-clean,
§7 owner decisions, §9 audit nightly verifier, §12 the worker/E2E saga (+.1 checkpoint),
§13 metrics resilience, §14 this close-out. Everything UNCOMMITTED on `markbook_phase_8`
per house rule (owner commits).

## 15. Fix #6 — access layer privilege-escalation hole (security)

While reviewing the `access` module (roles platform, the security-sensitive core), found that
`assign_role_permissions` (POST `/roles/{id}/permissions`) and `remove_role_permission`
(DELETE `/roles/{id}/permissions/{code}`) mutated **any** school role's grant set — including
the **Super Admin role** — with only `roles.manage` gating. The sibling endpoints all guard
that role (rename ↛, delete ↛, grant-role-to-user re-checks `roles.manage`), and the seed
grants `roles.manage` to non-super-admin **preset** roles, so a delegated admin could strip
`roles.manage`/`users.edit` off the Super Admin role → role-administration lockout /
privilege confusion. **Fixed** by refusing permission-grant mutation on any `is_super_admin`
role (422, same wording style as rename/delete). New regression test
`test_super_admin_role_grants_are_immutable` (remove → 422 + assign → 422 + a normal role
still mutable → 204 + DB check that the SA grant set is untouched). roles suite 8/8. API is
restarted to serve it.

**§15.1 final-final gate (post fix #6, ~02:35 local):** API **430/430** (junit, 0 fail),
web 91/91 + tsc clean, E2E 4/4, ruff clean, mypy src clean, import-linter 4/4 KEPT. Night
summary for the owner: dashboard populated; six fixes (import-linter, mojibake, people
TOCTOU, audit nightly verifier built, metrics resilience, super-admin-role grant immutability)
plus the worker/E2E outage saga. Owner decisions needed (unchanged, §7): missing
`GET /audit-events`, freshness-counts-pending, revoked identity unreusable, idempotency
double-run window, nightly verify window 02:30 UTC + no alert transport, worker image
rebuild on any new worker-side module.

## 16. Post-close scan: sync + documents authz, landmine sweep (~02:50 local)

Ran the remaining unreviewed surfaces + an automated landmine sweep. **All clean, no new
fixes — recorded so tomorrow doesn't re-scan them:**

- **Sync router/service (§11)**: `/push` `/bootstrap` `/pull` gated (`authenticated()` by
  design — per-op enforcement lives in the service: duplicate-check-first replay, unknown
  op_type rejected, active+owned device required else DEVICE_REVOKED, `scores.enter`
  re-authorise + assigned scope in `_apply_op`). `/devices/approve` → `devices.manage`,
  register/list/revoke → `authenticated()` with explicit manager checks. Sound end to end;
  matches log-13's notes (op settlement + Decimal guard already verified clean).
- **Documents router**: report-cards/transcripts enqueue → `reports.view` /
  `transcripts.generate` + idempotency; list/download → `reports.view`, presigned expiry
  previously verified. Consistent with the seam review.
- **Landmine sweep (whole `src/app`)**: no `except: pass` / bare excepts; no naive
  `datetime.now()`/`utcnow()` (all tz-aware); no unfiltered redirects; no hardcoded
  non-dev creds; single benign `type: ignore` (logging no-any-return). All `except
  Exception` sites checked: Argon2 verify swallows-to-False by design (fail-closed),
  job runner `log.exception` + `_settle_failed`, middleware/metrics guard log,
  redis/job-queue degrade-with-log, auth dependency returns JSON 401/403.

Everything remains UNCOMMITTED on `markbook_phase_8` (house rule). Final gate unchanged:
**API 430/430, web 91/91 + tsc, E2E 4/4, ruff, mypy src clean, import-linter 4/4 KEPT.**

## 17. Handover checklist (owner, morning)

- [ ] Commit the change set on `markbook_phase_8` (do not cherry-pick out; it is one
      coherent batch: dashboard + 7 fixes + worker audit cron + regenerated client).
- [ ] Decide the six §7 items (missing `GET /audit-events`, freshness counts, revoked
      identity reuse, idempotency double-run, verify-cron alert transport + 02:30 window,
      worker image rebuild on new modules).
- [ ] Confirm the nightly `audit.verify_chains` first pass fired (02:30 UTC) — check the
      counter `markbook_audit_chain_breaks_total` if you want zero.

## 19. ✅ Audit cron first live pass CONFIRMED (~02:56 UTC)

The 02:30 UTC pass **fired exactly on time** (`docker logs infra-worker-1`): `audit_chain_ok`
for the school, then `audit_verify_pass_done broken=0 schools=1`; counter
`markbook_audit_chain_breaks_total` still `0.0`. The nightly hash-chain verifier built
earlier tonight is **proven running as scheduled**, not just imported. The only remaining
piece of that §7 item is the **alert transport** — on a future `broken>0` the job logs
`log.error` + increments the counter but currently pages nobody; that stays an owner
decision (email/webhook transport, or accept counter-only).

## 18. Fix #7 — test-isolation leak: API pytest orphans arq jobs on the LIVE queue (~03:30 local)

**Symptom observed on the live worker:** a 96-line burst of `process_job_missing` /
`documents_job_missing` errors at 01:35 local — the worker popped 96 unique arq jobs from
Redis whose `jobs` rows it could not find. **Root cause proven directly:** none of the 96
job_ids exist in the compose DB (`jobs` or `outbox_events` payloads — the real `jobs` table
holds 19 rows), so they were never created there. The mechanism: API pytest (testcontainers
**Postgres** throwaway per session) runs the app against the **shared compose Redis**
(`MARKBOOK_REDIS_URL`), so every `enqueue_job()` write path pushes a real arq job to Redis
while its durable row lands in the ephemeral DB no worker services — the live dev worker
then pops them and drops each with a fake "job missing" error. Benign for correctness
(handler no-ops on a missing row), but it floods live worker logs with ~100 fake errors per
test run and can look like lost production jobs.

**Fixed by making enqueue a no-op under pytest:** `tests/conftest.py` sets
`MARKBOOK_TESTING=1` at import; `enqueue_job` returns `True` (same caller-facing semantics,
durable row untouched) before touching Redis when the flag reads `1` at call time. Verified
the flag is absent from both compose containers (dev/prod unaffected — the guard is
intended-identical for the API serving real traffic). No pytest test asserts arq enqueue
(throttling's fake redis is a separate module), so nothing is masked. New
`tests/unit/test_job_queue.py`: no-op-under-test, still-pushes-not-testing (fake pool
records the enqueue), best-effort False on unreachable Redis, + RedisSettings parsing
(2). Unit suite green. Logged as **fix #7**; API code changed so the compose API was left
running on the old image for this one (guard is inert there anyway) — a plain
`docker compose restart api` picks it up whenever, no rebuild needed.

## 20. The five-item Phase-8 brief — audit review, the UNIVERSAL system, device re-register, idempotency, cron alert (done, ~12:00→15:15 UTC)

The owner came back on seat with five numbered items. All are DONE (uncommitted, still on `markbook_phase_8`). Their words:

> 1. build it — *the audit review side* 2. build the UNIVERSAL system 3. build 3 — *device re-register* 4. fix the non-atomic idempotency 5. the audit cron alert should be sent to the universal system with details

### Item 1 — audit events review endpoint (spec §6.6 gap)
`GET /api/v1/audit/events` — the read side of the audit log, gated on `audit_logs.view` (the `audit_logs.view` permission the spec promised but no endpoint used). Service layer reuses `AuditService`'s chain integrity check: a tampered chain is reported, not hidden. 4/4 API tests (`tests/api/test_audit_api.py`), plus the dashboard/audit visibility verified.

### Item 3 — device re-register
A revoked login device returns to the pending-approval queue. API: `POST /api/v1/sync/devices/{device_id}/re-register` (manager can re-register any school device, an owner only their own; refuses unless the device is revoked with a stored identity). Web: "Re-register" button on revoked devices. 4/4 API tests (`test_device_reregister_api.py`) + 2 new web tests.

### Item 4 — non-atomic idempotency — FIXED
The idempotency rewrite, in detail: the old guard reserved+committed and the business write committed separately — a crash between them left a dead reservation that wrongly swallowed a retry. Now reservation **and** the real write commit in **one transaction**, so a retry either finds the stored result or the reservation simply doesn't exist. 19/19 green.

### Item 2 — the UNIVERSAL system (governing realm for all schools)
The controlling system for every school on markbook. New, tenant-free realm (no school row-level security — it sits *above* all schools):

- **Migration 0016** (`system_alerts` table: the school-wide alert box — notifications, update alerts, internal comms — with a nullable `school_id` meaning system-wide, severity, code, JSON details, `seen`).
- **`require_system_admin()`** — a new access dependency: a decoded, valid login is not enough; the account must hold `is_super_admin` in the users table. Applied to **every** `/api/v1/system/*` route.
- **Alert box** `GET/POST /api/v1/system/alerts` (operator posts a notice; list is keyset-paginated newest-first across EVERY school).
- **School registry** `GET/POST /api/v1/system/schools` (operator registers a school before it starts) + per-school **footing** `GET /system/schools/{id}/footing` (device + active-user counts — a tenant-RLS table, so that one transaction re-scopes to the named school).
- **First-device approval** `POST /system/schools/{school_id}/devices/{device_id}/approve-first` — the moment a school joins, the operator approves its first device (which normal on-site device approval then continues from). The API endpoint is tested; the console UI for it is a follow-up (see below).
- **Web operator console** — `/system` page, visible in the shell nav **only** to a super admin (a blocked deep link doesn't even mount the console's data hooks). Renders the alert box (the `audit.chain_break` row from item 5 appears on it), a "post notice" form, the registry with per-school footing, and a "register school" form. 4/4 web tests.
- The shared `@markbook/api-client` was regenerated from the running API's openapi; dev DB migrated to `0016_system_realm` via `scripts/upgrade_dev.py`; dev API restarted and `/health` green with the new routes live.

### Item 5 — the audit cron break now goes to the universal system, with details
The nightly `verify_chains` job previously only bumped a metric. Now, for **each** broken school it writes a `system_alerts` row: `code="audit.chain_break"`, `severity="critical"`, `details` containing `{error_count, errors, job:"audit.verify_chains"}` — the exact chain-failure details land in the operator's alert box. The one pre-existing unit test that claimed "the alert = the metric" was updated to the new transport: it now creates the bare `system_alerts` table and asserts the alert row (school, severity, code, details) is written too. 2/2 job-alert tests.

### Final figures
- API: **455 tests**, full suite green (incl. the 7-item system suite, 2-item job-alert suite, 4-item re-register suite, 4-item audit suite). Also ran: first-pass idempotency 19/19.
- Web: **97/97** (19 files), `tsc -b` clean, no eslint config in the repo (not a real gate).
- Backend: `ruff check .` and `mypy src` both clean.

### Known / next (owner decision)
- The **System console's first-device-approval UI** is not built yet — the endpoint exists and is tested, but there is no button/screen to drive it from the web. Natural next step.
- Everything stays **uncommitted** on `markbook_phase_8` (owner stages/commits).

## 21. ✅ The universal system was EXTRACTED per the owner ('undo it and create a new project') (~2026-12-29)

> Read the settled plan first: **[17-versal-decision-record.md](17-versal-decision-record.md)**.

The §20 embedded universal system is **gone from markbook** and becomes a **standalone project: VERSAL**
(the owner retired the name "markbook-throne"). Everything §20 added was undone to the committed state:

- Removed: `src/app/system/` module (router/service/repository/schemas), the three
  `system_alerts` / `approved_devices` / `school_registry` tables in **migration 0016**
  (deleted from the versions dir), `require_system_admin` dependency, the `health/check` +
  `/api/v1/system/*` routes, the `SystemPage` web screen + its nav item + 4 tests, and
  `job_alerts` (`alarm`) tables. **Dev DB downgraded to 0015 and verified.**
- Kept (the brief's items 1/3/4 — they belong to markbook itself): the **audit review
  endpoint**, **device re-register**, and **atomic idempotency keys**.
- **Item 5 now ships out instead:** the nightly `verify_chains` job's chain-break is sent as a
  best-effort webhook to the universal system (`MARKBOOK_THRONE_URL`/`MARKBOOK_THRONE_TOKEN`,
  **no-op when unset**), carrying the full `{error_count, errors, job}` details. The 2/2
  job-alert tests were kept and made **offline-first** (unconfigured path stays silent) + a new
  `_ship_to_throne` unit test. The stale webhook env names (`_THRONE_`) are a legacy of the old
  name; once VERSAL exists, point them at VERSAL.

### Extraction state (verified 2026-12-29 ~18:25 local)
- Live API restarted; OpenAPI has **0** `/system` paths (78 API paths total).
- `@markbook/api-client` regenerated: `/system*` types gone, `re-register` routes intact.
- API suite + web suite re-run **green** (see dropped counts below); `ruff check` clean,
  `mypy src` clean, `tsc -b` clean.
- Pre-existing note: `ruff format --check` reports **15 unformatted committed files** (e.g.
  `academic/service.py`, `dashboard/*`) — pre-existing debt at HEAD, untouched by this
  extraction.

### Final figures after the extraction
- API: suite re-run (was 455 built-in; the 7-item system + 2-item job-alert test files are
  gone), all green.
- Web: **93/93** (18 files, down from 97 — the 4 SystemPage tests are gone), `tsc -b` clean.

### Next
- **Build VERSAL v1** per the build order in §10 of
  [17-versal-decision-record.md](17-versal-decision-record.md) — the brained governance app.
- Everything stays **uncommitted** on `markbook_phase_8` (owner stages/commits as always).
