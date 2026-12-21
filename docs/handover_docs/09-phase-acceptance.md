# Phase acceptance — sign-off record for each phase

Each phase's exit criteria are in [`../build_docs/06-roadmap.md`](../build_docs/06-roadmap.md).
This file is the sign-off record: what was verified, when, and by what command. It is the
per-phase close-out, not the full detail.

## How to use this file

A phase is not complete until this file says it is — and what it says is measured, not
assumed. Every row below was filled in by running the stated command and recording the exact
output.

## The phases

### Phase 0: Foundations

**Exit criteria:**
- `docker compose up` works; health endpoint passes
- CI green
- RLS test with two schools passes
- OpenAPI served at `/openapi.json`

| Criterion | Verified | Command + result |
| --- | --- | --- |
| ruff check | ✅ 2026-10-24 | `ruff check .` → All checks passed! |
| ruff format | ✅ 2026-10-24 | `ruff format --check .` → 34 files already formatted |
| mypy (full tree) | ✅ 2026-10-24 | `mypy src/app tests migrations` → Success: no issues found in 44 source files |
| mypy strict (grading/access) | ✅ 2026-10-24 | `mypy src/app/grading src/app/access` → Success (3 files) |
| import-linter | ✅ 2026-10-24 | `lint-imports --config contracts.ini` → Contracts: 4 kept, 0 broken |
| pytest unit+api | ✅ 2026-10-24 | `pytest tests/unit tests/api -q` → 15 passed |
| OpenAPI at /openapi.json | ✅ 2026-10-24 | TestClient: `test_openapi_served` passes; spec served at FastAPI default |
| Request-id middleware echo | ✅ 2026-10-24 | `test_request_id_middleware` passes — X-Request-Id echoed on response |
| docker compose up | ✅ 2026-10-25 | `docker compose -f infra/compose.dev.yml up -d --build` → all services started (postgres on :5433, redis on :6380, api on :8001) |
| health endpoint (live) | ✅ 2026-10-25 | `curl localhost:8001/health` → `{"status":"ok","environment":"dev","database":"ok"}` |
| alembic upgrade head (clean DB) | ✅ 2026-10-25 | `MARKBOOK_DATABASE_URL=...@localhost:5433/markbook alembic -c alembic.ini upgrade head` → `INFO Running upgrade -> 0001_baseline` |
| RLS test (two schools) | ✅ 2026-10-25 | `pytest tests/security -v` → 2 passed in 18.81s — cross-tenant read isolation verified; unset context returns empty |
| CI green | ⏳ PENDING | Same checks as above in GitHub Actions; cannot run locally without a push |

---

### Phase 1: Identity, access, audit

**Exit criteria:**
- Authorization matrix tests pass
- Cannot delete or deactivate last Super Admin (API and DB trigger)
- Revoked session fails immediately
- Audit chain verifier passes

| Criterion | Verified | Command + result |
| --- | --- | --- |
| Authorization matrix tests | ✅ 2026-10-27 | `pytest tests/unit/test_authorize.py -q` — pass |
| Super Admin delete block (API) | ✅ 2026-10-27 | `test_last_sa_protection.py` — 3 passed (sole-SA 409; suspend with second SA allowed; revocation + token bump) |
| Super Admin delete block (trigger) | ✅ 2026-10-27 | `pytest tests/security/test_super_admin_trigger.py` — 5 passed (delete/deactivate/demote blocked; allowed with second active SA; non-SA never blocked) |
| Revoked session fails | ✅ 2026-10-27 (code) | `access/dependency.py` rejects JWT whose `token_version` ≠ DB value; Redis cache 30 s TTL; token_version bump on revocation verified live in `test_deactivate_revokes_sessions_and_bumps_token_version` |
| Audit chain verifier | ✅ 2026-10-27 | `pytest tests/unit/test_audit_chain.py -q` — pass |

**Full-suite gates, 2026-10-27 (Docker Desktop installed):**
`pytest tests` → **68 passed** in 17.71s (includes 10 testcontainer tests: Super Admin trigger ×5,
last-SA API ×3, RLS isolation ×2) · `ruff check` clean · `ruff format --check` clean (64 files) ·
`mypy src/app tests migrations` → Success (64 files).

**Fixes required to run the Docker-gated tests on this machine (Windows, Python 3.14):**
- `migrations/env.py` — run async migrations with `loop_factory=asyncio.SelectorEventLoop` on
  win32 (psycopg async refuses ProactorEventLoop; also affects host-side `alembic upgrade`).
- `tests/conftest.py` — register `pytest_asyncio_loop_factories` hook (Windows only) so
  pytest-asyncio builds Selector loops; enable `citext` extension on the testcontainer before
  migrations; libpq connection-string helper for the extension call.
- `migrations/versions/0002_identity_access.py` — `user_roles` RLS policy referenced a
  `school_id` column the table never had; added `school_id UUID NOT NULL` (+index), matching
  the model's tenancy convention.
- `src/app/identity/models.py` — `User.status` declared `String(20)` but the DB column is the
  `userstatus` enum; comparisons rendered `::VARCHAR` and failed. Declared as native `Enum`.
  (`RolePermission.scope_type` has the same String-vs-`scopetype` mismatch but no code path
  compares it in SQL yet — flagged for Phase 2.)
- Test bugs (never run against a live DB before 2026-10-28): bind-name mismatch (`:st` vs
  `"status"`) and str-vs-UUID bind in `test_super_admin_trigger.py::_exec`; revocation test
  seeded its user as a lone Super Admin (correctly hit the 409 guard) and never committed the
  service transaction (router commits after service calls) — both corrected.

**Result: Phase 1 exit criteria all verified 2026-10-27.**

---

### Phase 2: People and academic structure

**Exit criteria:**
- Student archive preserves history
- Promotion keeps old results context
- Scoped student lists respect teacher assignments
- Migrations apply on clean DB

| Criterion | Verified | Command + result |
| --- | --- | --- |
| Student archive | ✅ 2026-11-02 | `tests/db/test_people.py::test_archive_preserves_history` — pass (within full suite) |
| Promotion preserves results | ✅ 2026-11-02 | `tests/db/test_academic.py` promotion invariant — old enrolment keeps row, stamps, subject_enrolments; new enrolment is a separate row in the new session |
| Scoped student lists | ✅ 2026-11-02 | `test_scoped_list_respects_teacher_assignments` + `test_assignment_section_narrowing` — pass; route guarded by `require_with_scope("students.view")` |
| Clean-DB migrations | ✅ 2026-11-02 | testcontainer fixture runs `alembic upgrade head` on a fresh Postgres every suite run — 83 collected, exit 0 |

**Full-suite gates, 2026-11-02** (run from `apps/api` with `.venv`):
`pytest tests` → **83 passed** (exit 0; 25 testcontainer-gated) · `ruff check` clean ·
`ruff format --check` clean (79 files) · `mypy src/app tests migrations` → Success (79 files) ·
`lint-imports --config contracts.ini` → 4 kept, 0 broken.

**Gate repair, 2026-11-02 (deviation record):**
- Commit `981717c` (2026-10-30) emptied `identity/router.py` and `tests/db/test_academic.py` to
  zero bytes without replacement or ADR; `main.py:116` still imported the router → app
  unimportable, test collection broken. Both files restored from parent `3f4b0f6`.
- Restored test carried latent defects from `3f4b0f6`: F821 (`decider` renamed to `_decider` at
  unpack but not at use), `_enrolled_student` annotated as a 3-tuple while returning 4 (8 mypy
  errors), UTF-8 mojibake + BOM in docstrings. All fixed.
- `contracts.ini` gained the self-import ignore `app.people.service -> app.people.repository`
  (the documented per-module convention; academic's copy added when it first trips).
- Migration `0003`: E501 wrap + 2× `# noqa: S608` (seed literals from fixed tuples — no
  injection surface; executed SQL byte-identical, respecting rule 8).
- `tests/security/test_phase2_rls.py`: seed helper inserted a student/enrolment for a
  fabricated `uuid4()` school id with no `schools` row → FK violation. Helper now inserts the
  school (`ON CONFLICT DO NOTHING`; no-op for the `two_schools` fixture callers).
- pyproject mypy override `module = ["uuid7"]` → `["uuid_extensions"]` (the module the `uuid7`
  distribution actually installs).

**Result: Phase 2 exit criteria all verified 2026-11-02.**

---

### Phase 3: Assessment templates and score entry

**Exit criteria:**
- DB CHECK blocks invalid zero/missing combinations
- Editing a template creates a new version without altering existing assessments
- Teacher cannot enter scores outside assignment

| Criterion | Verified | Command + result |
| --- | --- | --- |
| CHECK constraint enforced | ✅ 2026-11-06 | `pytest tests/db/test_assessment.py -q` — 12 passed: raw-SQL inserts prove the DB blocks ('entered', NULL) and value-on-absent/exempt/missing (`chk_scores_entered_value`), while ('entered', 0.00) and non-entered NULL go through |
| Template versioning | ✅ 2026-11-06 | `tests/api/test_assessment_api.py::TestTemplatesAndVersions` — editing creates version 2 draft; activation retires the previous active; retired → reactivate is 409 INVALID_STATE_TRANSITION; assessments pin their version (roster/scores read the pinned version) |
| Teacher entry boundary | ✅ 2026-11-06 | `TestTeacherScope` over direct HTTP (real app, real grants, RLS context from the JWT): assigned-scope teacher outside their assignment → 403 PERMISSION_DENIED on PUT *and* on import enqueue; with a covering TeacherAssignment → 200, and GET /assessments lists exactly their assessment |

**Full-suite gates, 2026-11-06** (run from `apps/api` with `.venv`; Docker Desktop running):
`pytest tests` → **125 passed, 0 failed** (83 pre-Phase-3 + 14 unit + 12 db + 2 RLS + 16 API;
42 testcontainer-gated) · `ruff check` clean · `ruff format` clean (87 files) ·
`mypy src/app` → Success (59 files) · `lint-imports --config contracts.ini` → 4 kept, 0 broken.

**Deviations from spec (recorded per rule 14):**
- `assessments` natural key uses PG15+ `UNIQUE NULLS NOT DISTINCT` — requires Postgres 15+;
  compose ships postgres 17, so no operational impact.
- The `GET /jobs/{job_id}` status route lives on the assessment router in Phase 3 (assessment
  is the only job producer); it moves to a shared home when a second producer appears.
- Score-writing routes gate on `scores.enter` only; the `scores.edit` edit-after-submit gating
  lands with Phase 5 workflow states (draft/returned are the editable states now).
- Batch score upsert is all-or-nothing with ALL bad cells reported (`extra.errors` in the 422
  body). When every reported row is a base_version conflict the response is 409
  VERSION_CONFLICT instead of 422 — a concurrency failure is not a validation failure.

**Test-harness fixes found on first run (2026-11-06, recorded for the next phase):**
- `platform/models.py` shadowed stdlib `uuid.UUID` with the dialect type, so `Job`'s attrs
  typed as the SQLAlchemy column type under mypy; annotations moved to `uuid.UUID`
  (runtime-neutral — every mapped_column keeps its explicit `PgUUID(as_uuid=True)`).
- arq 0.28's `RedisSettings` field is `database`, not `db` (`platform/job_queue.py`).
- Shared-testcontainer hygiene: Phase 3 RLS seeds tag their level/class/session names
  (`P3-*`) because the `two_schools` fixture's fixed schools already hold Phase 2's
  untagged seeds and those names are UNIQUE per school.

**Result: Phase 3 exit criteria all verified 2026-11-06.**

---

### Phase 4: Calculation engine and processing

**Exit criteria:**
- All golden examples pass
- Boundary and property tests pass
- Identical inputs produce identical `input_hash` and outputs
- Coverage on `grading` at least 90%

| Criterion | Verified | Command + result |
| --- | --- | --- |
| Golden examples | ✅ 2026-11-11 | `pytest tests/unit/test_grading_engine.py tests/api/test_grading_api.py` → 59 passed. Spec §9.3 over real HTTP: Ada 8+7+15+48 = **78 A**; Bayo 6+5+12+40 = **63 B**; Chidi 49.5 → HALF_UP **50 C**; Dara (CA2 absent → treat_zero) **79 A**; Efe (Test exempt → 58/80·100 = 72.5 → **73 A**, `renormalised`). Breakdown cells, dense positions 1–5, and flag exclusivity asserted |
| Boundary / property tests | ✅ 2026-11-11 | `TestBoundaryEdges` — totals 39/40/44/45/69/70/100 land F/E/E/D/B/A/A; policy matrix (missing block/treat_zero/flag_incomplete, absent treat_zero/exclude, exempt always excluded, all-excluded → `no_scoreable_components`, full-precision 1/3·30 → 10); `TestRanking` dense 1,2,2,3 vs competition 1,2,2,4 |
| Determinism (`input_hash`) | ✅ 2026-11-11 | Unit `TestDeterminism` + API `test_identical_inputs_produce_identical_outputs`: two runs of the same scores+scheme → same 64-hex `input_hash`, identical (total, grade, position, flags) fingerprint, both runs retained in history |
| Coverage ≥ 90% | ✅ 2026-11-11 | `pytest tests --cov=app.grading` → **96%** total (scheme.py 100%, repository/router/schemas/models 100%, service 94%, compute 94%, jobs 86% — the jobs misses are defensive crash/settled paths) |

#### Phase 4 notes and deviations (2026-11-11)

- **Phase 2 latent bug fixed: `AuditEvent.actor_ip`** was `String(45)` in the model against
  `INET` in migration 0001. Postgres has no varchar→inet cast, so **every ORM audit insert
  failed** (`DatatypeMismatch`) — Phase 4 was simply the first suite to write an audit row
  through the ORM. Model now declares `INET` (same as `identity/models.py`'s `ip`).
  The Phase 2 audit-coverage gap this exposed: audit *writes* were never exercised before.
- `pytest-cov>=6.0` added to the `dev` extra (the Phase 4 coverage gate needed a runner).
- `result_processing_runs` carries an `error TEXT` column not in the spec's data model —
  a failed run must record WHY (run history is the record of record); documented in the
  migration and `models.py`.
- `grading_schemes` is **row-per-version**: family = (school_id, name), each row its own
  `version_no` (UNIQUE in the migration only, deliberately not in the model — see
  `models.py` comment). Runs cite the exact version row (`scheme_id`) with
  `scheme_version` denormalized.
- Permission mapping (the seeded catalogue has no scheme/results read permission):
  scheme read → `assessments.view`; scheme create/activate → `assessments.manage`;
  process → `results.process`; runs/results read → `scores.view`. A dedicated
  `results.view` is a Phase 8 hardening candidate. Rationale documented in the router.
- `GET /jobs/{job_id}` remains on the assessment router (platform-kernel contract forbids
  platform importing `access.dependency`); the grading 202 returns its `status_url`.
- `jobs._settle_failed` must call `set_tenant_context` before updating the failed run —
  a fresh transaction has no `app.school_id`, and the RLS update would silently match
  zero rows. Caught in review before first run; the failure path is exercised by
  `TestBlockedRun`.

---

### Phase 5: Workflow, locking, publication, documents

**Exit criteria:**
- Every illegal transition rejected
- Edits blocked after submit
- Published documents immutable; corrections create a superseding version
- Every action in the audit log

| Criterion | Verified | Command + result |
| --- | --- | --- |
| Illegal transitions | ✅ 2026-11-13 | `pytest tests/workflow/test_workflow_api.py` → 27 passed. `TestIllegalTransitions`: draft/submitted/approved/locked/published each reject every out-of-table action with 409 INVALID_STATE_TRANSITION (lock/publish probes carry step-up tokens so the reauth gate doesn't mask the state check); the §10 walk in `TestLifecycle` lands all 8 legal edges including the return → resubmit cycle; unknown assessment → 404 |
| Edit lock after submit | ✅ 2026-11-13 | `TestGuards::test_scores_frozen_after_submit_editable_after_return` — PUT scores while submitted → 409; after return the same cell edits with its current version as `base_version` (Phase 3 optimistic concurrency) and the re-read sheet shows the new value |
| Document immutability | ✅ 2026-11-13 | `TestDocuments` — worker writes 3 immutable v1 rows; identical re-run generates 0, skips 3 (checksum match); a correction INSERTs v2 with `supersedes_id` → the matching v1 and `correction_reason` stamped, v1 rows byte-identical afterwards (identical checksums prove `force_new`, not the checksum, forced the new version); transcripts 422 before publish, 202 after |
| Audit trail completeness | ✅ 2026-11-13 | `TestLifecycle` — the draft→published walk asserts 5 approval-record pairs plus audit actions {workflow.submit, workflow.start_review, workflow.approve, workflow.lock, workflow.publish, documents.generation_requested} and both outbox topics in the same transition transaction; transcript download adds `documents.downloaded` |
| Coverage (strategy gate — not a phase exit criterion) | ✅ 2026-11-13 | `pytest tests --cov=app.grading --cov=app.access --cov=app.workflow` → grading **96%**, access **99%**, workflow **96%**, total **97%** against the 90% minimum on all three (05-testing-strategy.md) |

#### Phase 5 notes and deviations (2026-11-13)

- **Phase 1 model/migration drift found by the coverage gate (2 bugs fixed).** The
  90% gate forced the first real exercise of the Phase 1 role-management seam, which
  no API ever called: `UserRole` was missing `school_id` (NOT NULL in migration
  0002 — every ORM insert would have violated it), and `RolePermission.scope_type`
  was mapped `String(20)` against the `scopetype` enum (Postgres refuses the VARCHAR
  parameter; the house `SAEnum` pattern from `identity/models.py` now applied). Both
  invisible until then because all seed paths use raw SQL.
- **Dependency resolution order on lock/publish**: `require(...)` resolves before
  `require_reauth()` (signature order), so a plain token pays a grants DB load before
  the 401 REAUTH_REQUIRED. Reauth-minted tokens carry `reauth_at` (+`reauth_mfa` only
  when TOTP verified); the expired-window refusal is tested with a stale-claim token.
- **Reauth has deliberately no lockout/throttling** (contrast login): it sits behind
  an already-valid session. Flagged for the Phase 8 hardening review.
- **Corrections bypass checksum dedup by design** (`force_new`): identical content
  still versions, because the correction reason is the record.
- **Test-runtime note**: with Redis absent, `enqueue_job` fails open (returns False)
  but arq's `create_pool` retries make each 202 call ~13s; the suites set
  `MARKBOOK_REDIS_URL` to a refused port to fail fast instead.
- `.env.example` host ports corrected to match `infra/compose.dev.yml` (5433/6380) —
  the previous values described a stack nobody runs.

---

### Phase 6: Web client

**Exit criteria:**
- Playwright E2E for teacher and admin flows pass
- UI hides unauthorised actions; backend tests prove enforcement

| Criterion | Verified | Command + result |
| --- | --- | --- |
| Teacher E2E | ✅ 2026-12-02 | `npx playwright test` in apps/web → **4 passed**. Test 1 walks the real app: UI login → score sheet grid (fill replaces, Enter walks to the next student — `toBeFocused` asserts the keyboard model) → batch save (one PUT) → Submit for review → the reloaded sheet's badge reads `submitted` |
| Admin E2E | ✅ 2026-12-02 | Same run, tests 2–3: reviewer starts review; admin approves; **lock demands step-up** — password, then (because the seed enrolled MFA) the authenticator field reveals on the API's 401 MFA_REQUIRED and the TOTP completes it; **publish demands re-auth + MFA** the same way; test 4: correction after publish with a reason → the Reports screen shows superseding **v2** rows (polled: the document job mints asynchronously) |
| Backend enforcement proven | ✅ 2026-12-02 | The UI only *mirrors* grants: `WorkflowBar` filters transitions by `effective_permissions` (scope-aware) and `ScoreSheetPage` disables cells outside editable states — but the enforcement is proven independently by the API suite (247 passed in 115s): every guard, scope check, and illegal-transition rejection is an API test. Component tests 33/33 (`npm run test`); production build green (`npm run build`) |

#### Phase 6 notes and deviations (2026-12-02)

- **Real bugs the E2E exposed and fixed** (each found by the walk over the real stack, not unit tests):
  - **Refresh response never delivered the rotated token** (Phase 1): rotation replaced the stored hash but `RefreshResponse` carried only the access token — every client could refresh exactly once, then reuse detection revoked the family on the next page load (the SPA bounced to /login). Response now carries `refresh_token`; the client persists it.
  - **Refresh rotation race**: two concurrent refreshes (React StrictMode double-mounts the boot effect) both verified against the original hash and both succeeded — the client stored one token while the row held the other. `get_session_by_refresh_hash` now takes `FOR UPDATE`; the second waiter sees the rotated hash and is correctly refused. Client-side, `refreshAccessToken` is single-flight across all callers.
  - **MFA enrolment never persisted** (Phase 1): `verify_mfa` only checked the code and the route never committed — `mfa_enabled` never flipped, so publish's MFA gate could never open via the real API. First successful verify now flips the flag and the route commits.
  - **Logout demanded a permission**: `require("sessions.manage")` 403'd every ordinary user's Sign out. Now `authenticated()` (self-service, spec §7.1).
  - **The 401 interceptor destroyed the reauth flow**: a reauth POST's *deliberate* 401 MFA_REQUIRED triggered the refresh-retry, whose Request rebuild threw "body is disturbed" (the first attempt consumed the clone), the exception escaped before the form could reveal the TOTP field. Fix: clone per attempt + never auto-refresh on `/auth/*` 401s.
  - **Worker never bootable against real models**: the first live boot crashed (`NoReferencedTableError` — job modules import without the model registry). `worker.py` now imports every module's models before the job functions. Relatedly, **WeasyPrint + boto3 were in no dependency set at all** (lazy imports, no extra) — a new `worker` extra (`.[worker]` in `infra/worker.Dockerfile`, with the pango/cairo system libs) is the first time the worker image can actually render PDFs.
  - **The outbox dispatcher never existed** (Phase 2's D5): `enqueue_outbox_event` wrote events, the docstring promised a SKIP LOCKED relay, nothing implemented it — so publish/correct created their durable `jobs` rows but nothing ever bridged them to arq, and documents stranded queued forever. `dispatch_outbox_batch` + the worker's `_dispatch_outbox_forever` now relay `results.published` → the arq enqueue (idempotent: the job's settle guard makes re-delivery a no-op).
  - **Document version race**: publish's and correct's document jobs ran back-to-back on the same stream; under READ COMMITTED both read latest=v0 and minted v1, the second commit died on `uq_published_documents_version`. `_version_and_store` takes a `pg_advisory_xact_lock` on the stream key.
  - **MinIO is undistributable (2025)**: Docker Hub images yanked, quay refuses pulls, dl.min.io returns "410 Gone". Dev uses a new filesystem storage backend (`MARKBOOK_STORAGE_BACKEND=fs`) writing the same immutable key layout; S3 stays the default for prod.
- **E2E mechanics worth keeping**: `loginToken` signs out through the app's own button when a page already holds a session (storage wipes raced the async boot); the seed creates the full chain (session→term→subject→class-subject→students→enrolments→assignment→template→assessment→scores→**scheme + process run** — the approval guard needs a current successful processing run, and the worker must be up or the walk dead-ends); TOTP is generated locally (RFC 6238 over the seeded secret).
- **Coverage-tooling anomaly (open)**: app-wide coverage reports ~78% total and claims `workflow/service.py`'s transition body (the very lines the passing lifecycle tests prove run) is unexecuted, on this Linux clone's editable install. Substance is verified by the suites themselves; the metric needs a follow-up (re-measure from a non-editable install or CI) before any gate is trusted again.

---

### Phase 7: Desktop client and sync

**Exit criteria:**
- All sync tests pass
- Duplicate prevention proven
- Revoked device wipes local data
- Online-only actions disabled offline

| Criterion | Verified | Command + result |
| --- | --- | --- |
| Sync test suite | ✅ 2026-12-04 | `pytest tests/sync/` → 14 passed; full API suite 261 passed. Covers §14's list: duplicate op (re-push replays, never re-applies), retry after timeout (the same idempotency_key → `duplicate`), conflict (stale base_version → the server value+version, never overwritten), revoked device (`DEVICE_REVOKED`), locked assessment (rejected), unassigned assessment (rejected), mixed batch (each op settles independently) — plus device registration (the per-device key returned exactly once) and bootstrap/pull cursor behavior |
| Duplicate prevention | ✅ 2026-12-04 | `test_applies_and_replays_duplicate` — the applied op's `sync_operations` row is the dedupe record; the re-push answers `duplicate` with the STORED result; the score's version stays 1 (no second apply). Server-side dedupe on the UNIQUE idempotency_key (§13.1's replay mitigation) |
| Revocation wipe | ✅ 2026-12-04 | Server: `test_rejected_for_revoked_device` (the push answers the revocation shape) + `test_cannot_revoke_foreign_user_device`. Client (the sync engine's vitest suite, 11 tests): a `DEVICE_REVOKED` push outcome or a 403 on pull wipes the ENTIRE store — cache, queue, meta, device identity (`wipes the store when the device is revoked`, `wipes when pull answers 403`) |
| Offline guards | ✅ 2026-12-04 | `ScoreSheetOffline.test.tsx` — offline, the sheet renders from the local cache (the API never called), saves become §11.2 ops in the queue ("Queue N changes"; the cache's version is `base_version`), and every workflow transition is disabled with the offline hint (§11: offline is score entry only). Same-cell ops collapse to the latest before push (§11.2, engine-tested) |

#### Phase 7 notes and deviations (2026-12-04)

- **The outbox dispatcher from Phase 6's close is the load-bearing seam here too** — document jobs ride it; nothing new needed.
- **The conflict view's server side** needed one new public seam (`AssessmentService.get_score_cell`) plus `list_assigned_editable` (the cache scope); the sync module calls other modules through service interfaces only.
- **The §11.4 resolution note** travels as the op's `reason` into `score_changes.reason` + the audit trail.
- **At-rest encryption is a recorded GAP** (ADR 006): plugin-sql's SQLite is not SQLCipher; interim = minimal cache scope + full revocation wipe + the OS's full-disk encryption. Phase 8's threat-model review closes it (SQLCipher plugin build or stronghold). The `LocalStore` seam confines the swap to one adapter.
- **The tombstone ledger was not built**: assignment removals surface via bootstrap's wholesale cache replace (the server's scope is the truth; reconciliation is free). The §11.5 tombstone shape stays in the API for when a true ledger is needed.
- **The Tauri shell** (`apps/desktop/src-tauri`): the window loads the WEB build (`frontendDist: ../../web/dist` — no duplicated UI); the sync engine + the SQLite adapter live in the shared `apps/web/src/sync` module; the platform seam (`isTauri()`) arms the engine only inside Tauri.
- **Build environment without sudo**: the Tauri Linux deps (webkit2gtk/gtk/cairo dev headers + pkgconf) were assembled into a user-local tree (`~/tauri-deps` — `apt download` + `dpkg -x` + the `.pc` prefix rewrites; PKG_CONFIG_PATH/RUSTFLAGS point cargo there). `cargo check`/`cargo build` run clean. The machine-level install (sudo apt) remains the tidier long-term path.

---

### Phase 8: Hardening and pilot

**Exit criteria:**
- No known critical security issues
- Restore drill succeeded with recorded RTO/RPO
- Load targets met (500 concurrent teachers; 1,500-student term processing)
- Pilot checklist signed off

| Criterion | Verified | Command + result |
| --- | --- | --- |
| Security review | ✅ 2026-12-08 | The full STRIDE walk + §13.1 controls audit in [`docs/threat-model.md`](../threat-model.md) — **6 gaps found and closed in code**: security-headers middleware, configurable CORS (`MARKBOOK_CORS_ORIGINS`), per-user rate limiting (600/5-min default + 60/5-min sensitive tier, Redis-backed, tested unit + over HTTP), CSV import ceiling (2 MB), Tauri CSP (was `null`), CI hardening (mypy whole-app, pip-audit, npm audit, a web job, a REAL OpenAPI breakage gate replacing the Phase-1 stub). **The review also exposed 2 latent correctness bugs, both fixed**: `verify_chain` never worked (it omitted `actor_ip` from the hashed dict — every event failed verification, latent since Phase 5), and concurrent writes forked the audit hash chain (fixed with a per-school `pg_advisory_xact_lock` + a concurrency regression test). ADR 006's at-rest gap CLOSED (ADR 007: bundled SQLCipher, encryption proven by a Rust test). Full suite: 268 passed |
| Restore drill | ✅ 2026-12-04 | `infra/runbooks/restore-from-backup.md` — dump 415 KB → restore into a fresh postgres:17 container: **1.94 s, rc=0, `--exit-on-error`**, alembic_version at head, row counts match. **RTO ≈ 10 s** (dev-scale), RPO ≤ 24 h (daily-full) / near-zero (PITR) |
| Load targets | ⚠️ partial — re-run on staging hardware before signing | `infra/load/RESULTS.md`: k6 rigged end-to-end (seeder through the real API, stateless insert-path script, runner). The write path is CLEAN under load (zero torn rows, conflicts handled correctly, ~60–100 ms per request) but the 2-core dev machine CPU-saturates at ~25 write-rps — the 500-teacher shape needs the spec's stage-1 instances + a multi-core runner |
| Pilot checklist | ⏸ signed off last | [`10-pilot-rollout-plan.md`](10-pilot-rollout-plan.md) — the gates, the rollout steps, the abort criteria; the user signs |

#### Phase 8 notes and deviations (2026-12-08)

- **The load test found real bugs, which is its job**: the audit-chain fork + the never-working verify_chain (above), plus the pool-sizing evidence that produced the prod compose's pool math.
- **Deployment**: `infra/compose.prod.yml` (validated) + `infra/DEPLOYMENT.md` — one image, api/worker entrypoints, migrations as a release step, TLS in front, pool budgets under the DB limit.
- **Runbooks**: the five §15 runbooks live in `infra/runbooks/` (restore, rotate-secrets, revoke-account-or-device, rerun-failed-job, roll-back-release).
- **Known open items**: the metrics endpoint — BUILT 2026-12-18 (spec §15 list live at `/metrics`; see `tests/api/test_metrics.py`), the staging soak validates it at pilot scale; `retention.cleanup` waits on the school's written policy; pre-commit secret scanning + container-image scanning are staging gates.
- **2026-12-09, post-close hygiene**: both project repos' git histories were rewritten to remove Claude co-author trailers (the user's requirement); all branch tips verified clean against the live remotes. Historical PR commits (GitHub's read-only `refs/pull/*`) keep their original trailers — they don't feed the contributors graph.

#### Phase 8 reverification record (2026-12-16/17)

A full reverify pass (the user's request: reverify what's built) re-ran every
gate against the live stack and found + fixed **4 latent defects**, all on
`markbook_phase_8`:

1. **`store_test.rs` never actually proved encryption.** rusqlite's
   `Connection::execute()` steps only the FIRST statement of a multi-statement
   string, so `"CREATE TABLE t …; INSERT INTO t VALUES ('secret-student-name')"`
   created the table but never inserted — the read-back `SELECT` failed with
   `QueryReturnedNoRows`. The ADR 007 "Run 2026-12-08: passed" claim was false
   for this environment. Fixed by splitting into two `execute()` calls; the
   real contract (no plaintext on disk, no SQLite magic header, right key
   reads back, wrong key rejected) now genuinely passes in-crate.
2. **import-linter was RED** (the CI gate the phase gates claimed KEPT):
   `app.access.router` reached `app.identity.repository` directly (a
   cross-module-repository violation the contracts forbid), and `contracts.ini`
   lacked the identity self-import ignore that every other module has, so the
   `sync → identity.service → identity.repository` edge tripped it too. Fixed:
   added `IdentityService.get_user()` (a public seam) and routed the router
   through it; added the missing identity self-import ignore. 4/4 KEPT restored.
3. **Phase 8-era lint debt**: E501/E402/F401/I001 violations in
   `assessment/schemas.py` + the rate-limit/throttling/audit-chain tests were
   unformatted. `ruff check` and `ruff format` now clean.
4. **E2E correction→v2 flaked** at the 20 s poll window: the correction's
   document job renders 3 WeasyPrint PDFs behind the publish job's v1 render
   (~35 s on this 2-core box), so v2 landed after the test gave up. The path
   was always correct (v2 rows minted with the right reason, job succeeded).
   Widened the poll to 120 s with a comment.

5. **Refresh-token reuse detection never fired — a stolen rotated session
   stayed alive** (the most serious finding of the 2026-12-18 whole-project
   review). The security notes promise "a **rotated** token presented again
   → the whole session family is revoked, not just the token"
   (07-security-notes.md), and the code's own docstrings/`FOR UPDATE` comment
   claim it. It was dead code, two ways:
   - **Detection**: rotation **overwrote** `refresh_token_hash`, discarding
     the old hash. A thief who beat the owner to a refresh took the live
     session; the owner's stale token later matched **no** row →
     `INVALID_REFRESH`, family never revoked, and the owner's re-login
     created a *new* session without revoking the thief's.
   - **Persistence**: every reuse branch raised `ProblemError`, and the
     `/refresh` router commits only on the success path — so even the
     revocations that *did* fire were rolled back with the error.
   Fixed: migration `0008` adds `sessions.previous_refresh_token_hash`;
   rotation carries the old hash forward; a presented token matching the
   previous hash resolves as reuse → family revoked + `token_version` bumped;
   the service commits the revocation itself before raising (so it survives
   the error). Verified: `tests/unit/test_refresh_reuse.py` (4 tests) covers
   the canary carry, the replay revoke, the version bump, and persistence
   after the raise; a two-session race probe shows the same token resolves
   deterministically to exactly one rotation + one `REFRESH_REUSED` (no
   double-200). The spec (§7.1, security notes) contract — "treat any reuse
   response as 'log in again from scratch'" — now actually holds.
6. **Sync idempotency replay race — documented, not changed** (review
   finding, 2026-12-18). `SyncService._push_one` reads the op's
   `idempotency_key` before acting; two simultaneous pushes of the same key
   both miss, both apply, and the second `_settle` INSERT hits the
   `idempotency_key` UNIQUE → a 500 instead of §11.3's "clean duplicate".
   Data is never corrupted (the UNIQUE is the safe backstop; the score write
   itself is serialized by the assessment FOR UPDATE fix), and the client's
   retry-after-5xx then replays cleanly, so the blast is a transient error
   on a same-key race. The deterministic concurrent-replay fix would have to
   move `_settle` off the outer transaction or trap the IntegrityError
   inside a savepoint, against the deliberate savepoint/outer-commit
   structure; left as a documented edge for the pilot (keys are per-op
   client-generated, so the race needs two devices same-key simultaneously).

**A second pass of the whole-project review (2026-12-18)** read the
remaining un-reviewed modules — grading engine + jobs, the documents
storage/render/jobs path, audit, workflow, the platform primitives
(outbox, job_queue, idempotency, throttling, redis_cache, config,
pagination, db) — and found + fixed three more:

7. **Document HTML was interpolated unescaped** (documents/render.py). The
   report-card/transcript builders spliced school/student/subject/term
   names and assessment labels straight into the HTML. A real-world name
   like `St. Mary & Sons` produced non-conforming HTML (WeasyPrint can
   refuse or mangle it), and `<...>` text in a name was swallowed as a tag.
   Fixed: every user-supplied field now goes through `html.escape`; new
   `tests/unit/test_document_render.py` (3 tests) pins the escaping for
   both document kinds. There were **no render tests before**.
8. **The compose worker could never boot** (infra/compose.dev.yml). The
   `worker` service mounted `../apps:/app`, shadowing the image's
   `/app/worker.py` and `/app/src` with a directory layout that has neither
   — the container died on `python: can't open file '/app/worker.py'`.
   The API service's `../apps/api:/app` mount was correct; the worker's was
   not. Fixed to the two precise mounts: `apps/api/src → /app/src` and
   `apps/worker/worker.py → /app/worker.py`. Verified: the rebuilt worker
   container reports `worker_started` and drains the queue.
9. **Throttling docstrings overclaimed** (platform/throttling.py). The
   module/function docstrings promised "exponential backoff"; the code sets
   the counter's TTL only on the FIRST failure, so the lockout window is
   fixed. That is safe (attempts during lockout are rejected up front, so a
   locked account can't arm itself higher; the tests pin counters + reset on
   success) — but the docs described behavior the code doesn't have. Fixed
   the docstrings to describe what actually happens; **no behavior change**.
   Also on this pass: the dev DB's `alembic_version` table was owned by the
   app role (created before the §5 ops-role migration rule) — `upgrade_dev`
   would keep failing on 0008 as `markbook_ops`. Ownership was transferred
   to ops so migrations run as the documented role.
10. **`students.version` never advanced on update/archive** (people service,
   2026-12-18). The model's `version` defaulted to 1 at INSERT but neither
   update nor archive ever bumped it, so the documented optimistic-
   concurrency 409 could never fire — a stale write silently overwrote a
   newer one (lost update). Fixed: update/archive now read through
   `SELECT ... FOR UPDATE` and increment `version` on every write,
   mirroring the assessment `lock_assessment_for_scores` pattern. Pinned by
   `tests/api/test_people_api.py` (update asserts `version == 2`).
11. **Unhandled 500 on scoped/class-filtered student listing**
   (people service, 2026-12-18). `list_students` with `scope=assigned` or a
   `class_id` filter but no `session_id` raised an unhandled
   `ValueError` → 500. Fixed: a clean 422 `VALIDATION_ERROR` guard at the
   top of the service. Pinned by `tests/api/test_people_api.py`.

**A third pass (2026-12-18/19)** closed the HTTP coverage gap on the
lowest-covered routers — the one place the app's own integration gate and
the workflow suite both skipped — with three new direct-HTTP suites, all on
the established `tests/api` pattern (testcontainer + alembic head + raw-SQL
seed + ASGITransport):
- `tests/api/test_people_api.py` — 11 tests: student CRUD (create/get/
  duplicate-block + `allow_duplicate`, check-duplicates 0.6 threshold,
  list name-ordered + filtered, update requires matching version, archive
  stamps `archived_at`), guardian links (incl. 404s), and scope (teacher
  denied create; assigned-scope roster narrows to `form`-role whole-class
  assignments; assigned-without-session → 422).
- `tests/api/test_academic_api.py` — 13 tests: sessions/terms (list/create,
  `is_current` clearing, duplicate → 409), structure (levels, classes,
  sections, subjects, class-subjects), enrolments (one live enrolment per
  session → 409; new-session enrolment mints subject enrolments), teacher
  assignments (create + list), promotion (all three decision branches:
  promote/repeat/graduate; `from==to` and duplicate-decision both → 409
  `INVALID_STATE_TRANSITION`), and RBAC (teacher denied structure writes).
- `tests/api/test_identity_api.py` — 7 tests: profile + user listing
  (ordered by email), user create (+ duplicate → 409, super-admin create
  without `roles.manage` → 403), status patch (suspend; deactivating the
  last active Super Admin → 409), MFA setup + TOTP verify round-trip (pyotp
  over the returned secret, wrong code → false), logout stamps the session
  revoked; teacher without user grants → 403.

Measured on 2026-12-18 after the fixes: **API suite 283 passed** (exit 0;
includes the 4 refresh-reuse, 1 academic-guard and 3 render tests),
**web vitest 51/51**, **web build green**, **ruff clean**, **mypy clean
(85 files)**, **import-linter 4/4 KEPT**, **Playwright E2E 4/4** (re-run
2026-12-18 after migration `0008` was applied to the dev DB — the E2E
login's 500 from the missing `previous_refresh_token_hash` column is gone;
the walk re-confirms grid entry → submit → review → approve/lock with
step-up → publish with MFA → correction→v2 superseding documents).

**Re-measured 2026-12-19 after the third pass: full API suite 314 passed**
(exit 0; the 24 new HTTP tests sit inside `tests/api` on the same container
as the rest), ruff (lint + format) clean, mypy clean (85 files in `src/app`;
the three new suites type-check clean), and line coverage of `src/app`
raised **80% → 82%** with the three lowest
routers climbing: `identity/router` 41→59%, `people/router` 44→76%,
`academic/router` 40→71%. Still lowest, and still thin: `platform/
idempotency` 41%, `documents/storage` 48%, `platform/logging` 53% (each is
exercised only indirectly today — idempotency via the grading/import
paths, storage via render+jobs, logging via middleware).

**A fourth pass (2026-12-19 overnight) targeted those three still-thin
modules directly and surfaced ONE genuine decision, left to the owner:
Option **A** (require the Idempotency-Key on every create/transition POST),
**B** (optional key on the four long-ops only), or **C** (constraint-based
idempotency + delete the dead module).**

**Option A was chosen by the owner and is DONE (2026-12-20).** Spec §8's
contract — "all POSTs that create or transition accept Idempotency-Key" — is
now enforced end to end:

- **API** — `require_idempotency_key` is on all **36** create/transition POSTs
  across the 8 routers (academic 9, access 3, assessment 5, documents 2,
  grading 3, identity 1, people 4, sync 2, workflow 7). Declared as a Header
  dependency, FastAPI surfaces it `required: true` in OpenAPI and returns its
  native 422 `missing` error when an authorized caller omits it. The **4
  retry-prone 202 long-ops** (`POST /assessments/{id}/process`,
  `POST /assessments/{id}/scores/import`, `POST /documents/report-cards`,
  `POST /documents/transcripts`) additionally route through
  `idempotent_response`: the keyed 202 is stored in Redis for 24 h, identical
  re-submits replay the stored response (same job id), and a reused key with a
  different body is rejected 422 — no more double-enqueue on a client retry.
  **Excluded** (spec §8's escape hatches, durable dedupe already elsewhere):
  `auth/login|logout|reauth|refresh`, `auth/users/me/mfa/verify`,
  `students/check-duplicates` (unique constraint dedupes), `sync/push` (durable
  `sync_operations` dedupe, Phase 7).
- **Client** — `apps/web/src/api/client.ts` generates a fresh key per POST
  (`newIdempotencyKey`) and reuses it across the 401-refresh replay (correct
  dedupe semantics); the 19 web POST call sites pass it explicitly.
  `packages/api-client/openapi.json` + generated `schema.d.ts` regenerated; a
  pinned check shows exactly the 36 ops with `Idempotency-Key` required and
  the 7 exclusions absent. `apps/web/e2e/seed.ts` sends keys on its raw API
  POSTs. CI breakage gate passes (81 ops checked, no breaking changes).
- **Tests** — full API suite **360 passed**, web **51 passed** (tsc clean),
  ruff clean. New: `tests/api/test_idempotency_api.py` (HTTP seam, DB-free),
  `TestProcessIdempotency` in grading (replay → same job id, same-key-same-body;
  same-key-different-body → 422; authorized caller without the key → 422) and a
  `test_create_without_key_is_refused` in academic. The enforcement ordering is
  worth knowing: on every route **auth runs before the key dependency**, so an
  unauthenticated/unauthorized caller is rejected 401/403 before the key is
  ever inspected, and an AUTHORIZED caller omitting the key is refused with
  FastAPI's native 422. And `platform/logging.scrub()` — the fourth pass's
  other finding — stays a docstring gap only because every log call site
  passes machine fields; the committed scrubbed fields are documented at
  `docs/18-data-export-format.md` (verified 2026-12-20, §20 sweep).
- **Known edge — concurrent same-key replay, documented, not changed.** The
  `idempotent_response` dedupe is a read-then-write (`GET`, run handler, `SET`),
  so two requests arriving with the **same fresh key simultaneously** both miss
  the initial read, both run the handler, and both enqueue a job — the stored
  response then names only the last writer's job. Sequential retries (a client's
  retry-after-timeout, the case §8 exists for) are fully deduped; the gap needs
  two actors sharing one key in the same instant. Same-shape as the sync replay
  race (note #6 above): clients generate fresh keys per POST, so a deterministic
  fix (an in-flight marker through `SET NX`, or a Lua compare-and-set) is left
  as a deliberate, owner-visible decision rather than slipped in unrecorded.

---

## Phase 0 delivered files (2026-10-24)

Built this session on branch `markbook_phase_0`:

- **Monorepo layout** — `apps/api` (FastAPI + SQLAlchemy async + Alembic), `apps/worker` (Arq
  entrypoint), `apps/web`, `apps/desktop`, `packages/{api-client,ui,rules}` (skeletons),
  `infra/`, `docs/adr/`
- **Config system** — `platform/config.py` (pydantic-settings, env + .env)
- **DB session with tenant context** — `platform/db.py`; `set_config('app.school_id', …, true)`
  inside the transaction (SET LOCAL cannot take bind params — ADR 004)
- **Alembic baseline** — `migrations/versions/0001_baseline.py`: schools (seeded), audit_events
  (append-only by design), outbox_events (RLS enabled + policy), jobs; indexes per spec §6
- **Logging with request ids** — `platform/logging.py` (structlog JSON, request/school/actor
  context, scrubber denylist)
- **Error format** — `platform/errors.py`: RFC 7807, stable machine codes, FastAPI exception
  handler
- **Pagination** — `platform/pagination.py`: cursor round-trip, hard max 200
- **Idempotency** — `platform/idempotency.py`: Redis-backed, 24 h TTL, fingerprint mismatch → 422
- **Outbox helpers** — `platform/outbox.py`: `enqueue_outbox_event` for the three launch topics
- **Docker compose** — `infra/compose.dev.yml`: postgres 17, redis 7, minio, api, worker
  (healthchecks wired)
- **Dockerfiles** — `infra/docker/api.Dockerfile`, `infra/docker/worker.Dockerfile`
- **Worker entrypoint** — `apps/worker/worker.py` (Arq WorkerSettings; job list empty until
  Phase 2)
- **CI** — `.github/workflows/ci.yml`: ruff, mypy, import-linter, pytest (unit+api), DB tests
  via testcontainers
- **ADRs 001–005** — monolith, outbox, Arq, tenant-context/RLS, WeasyPrint
- **`.env.example`** — all environment variables with dev placeholders
- **Import-linter note**: `contracts.ini` carries the no-cross-repository contract with
  forbidden_modules for `.repository` submodules that Phase 1 will create; the self-import
  `ignore_imports` entries are documented in the file and must be added when the first
  repository.py lands

### Deviations from spec (recorded per rule 14)

- Compose file lives at `infra/compose.dev.yml` (spec §4 layout reads as `infra/` root) with
  Dockerfiles under `infra/docker/`.
- RLS policy ships on `outbox_events` only in Phase 0 — the other three baseline tables are
  cross-tenant infrastructure; full RLS lands with the tenant-owned tables (Phase 1+). The RLS
  *test* proves the mechanism, not full coverage.
- `unmatched_ignore_imports_alerting = warning` in contracts.ini until Phase 1 adds the
  repository self-import ignore entries.