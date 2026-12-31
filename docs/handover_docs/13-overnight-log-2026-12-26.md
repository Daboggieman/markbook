# Overnight work log — Markbook API scan (2026-12-26 night → 2026-12-27)

> **Who this is for:** anyone new to software engineering. Every technical word is explained the
> first time it is used. The owner's brief this night was the same as Kairo's: go back to Markbook,
> scan it, find issues, improve things, and log progress and changes.
>
> Working branch: `markbook_phase_8` (clean tree at start). Owner commits/pushes everything.

## 0. Where the night started

- **Branch** `markbook_phase_8`, working tree clean, latest commits are the round-1 Phase 8
  features (device-gated login, device approval, roles + preset roles, student documents,
  educational levels, pagination/search).
- **Docker is not running tonight**, so every test that needs a real Postgres container
  (testcontainers) could NOT run: the DB-gated unit files, the whole `tests/api`, `tests/db`,
  `tests/security`, `tests/sync`, the web/E2E suites. That must be re-run on the next
  Docker-available machine. This log records what the static gates proved tonight.

## 1. First scan finding — the tree was NOT gate-clean (formatting debt shipped)

A clean tree should pass CI's static gates. It did not:

- `ruff check` → **2 errors** (`E501 line too long`) in `tests/api/test_device_gating_api.py`.
- `ruff format --check` → **17 files would be reformatted** across the recent Phase 8 work:
  the three latest migrations (`0011`–`0013`), `academic`, `people`, `access`, `identity`,
  `sync` routers/repositories/services, and three test files
  (`test_academic_api`, `test_people_api`, `test_device_gating_api`).

So the recent commits shipped with formatting not applied. **Fixed** — the two long lines were
wrapped by hand, then `ruff format` applied to all 17 files. Formatting is mechanical and cannot
change what the code does. After the fix:
`ruff check` → **All checks passed** · `ruff format --check` → 155 files formatted, none pending.

The last two stragglers were `tests/api/test_roles_api.py` and `tests/unit/test_device_gating.py`
(also formatted).

## 2. Second scan finding — a prod or staging boot with a weak JWT signing key was silent

The app signs access tokens with HS256 using `MARKBOOK_JWT_SECRET`. CI's run showed PyJWT
warnings: *"The HMAC key is N bytes long, which is below the minimum recommended length of 32
bytes"*. The dev default (`dev-only-change-me`) and the `.env.example` placeholder are short on
purpose, and the deployment doc already says "32+ random bytes" — but **nothing enforced that at
boot**. A prod boot accidentally configured with the dev default would sign forgeable tokens with
no error.

**Fixed** — a Pydantic validator in `src/app/platform/config.py`:
- When `MARKBOOK_ENVIRONMENT` is `staging` or `prod`, a `jwt_secret` under 32 bytes makes the app
  refuse to start, with a message that includes how to generate a good one.
- Dev keeps the short default (local work is not blocked — only deploys are).

New test file `tests/unit/test_config.py` (5 tests) pins: dev default accepted; prod/staging with
short secret rejected; prod with 32+ bytes accepted; non-deploy environments stay lenient.
→ **5/5 pass**, ruff + format + mypy clean on the changed files.

## 3. Third scan finding — pytest was warning about a future behavior change on every run

Every `pytest` run printed a `PytestDeprecationWarning`: the pytest-asyncio option
`asyncio_default_fixture_loop_scope` was unset, so a future pytest-asyncio version will silently
change how async fixtures get their event loops (the whole suite relies on a session-scoped
database fixture). **Fixed** by pinning `asyncio_default_fixture_loop_scope = "fixture-scope"` in
`pyproject.toml` — identical behavior today, no surprise change later.

## 4. Static baseline re-measured tonight (after the fixes)

| Gate | Result |
|---|---|
| `ruff check .` | **All checks passed** |
| `ruff format --check .` | **155 files formatted, none pending** |
| `mypy src/app` | **Success — 85 files, no issues** |
| `lint-imports --config contracts.ini` | **4/4 contracts KEPT** |
| `pytest tests/unit` (non-DB files) | **153 passed** |
| `pytest tests/unit/test_config.py` (new) | **5 passed** |

**Could not run (Docker down):** the DB/tests/api/security/db/sync suites, E2E/web. Everything
above is static + pure-unit proof only.

## 4b. Verification addendum — 2026-12-27 (handover hand-on)

Docker was brought back up on 2026-12-27 (Docker Desktop, server 29.8.2; compose
`redis` + `postgres` + `api` + `worker` running) and every suite that section 0
marked "could not run" was re-run:

| Gate | Result |
|---|---|
| `pytest tests` (full API suite, all Docker-gated files) | **403 passed**, exit 0 |
| Web component/unit (vitest) | **80/80 passed** (17 files) |
| Playwright E2E (4/4, live stack) | **4 passed** (59s) |
| `ruff check` / `ruff format --check` / `mypy src/app` / `lint-imports` | All clean / 85 files / 4/4 KEPT |

Two environment notes for the next machine:
- The API tests need the **compose Redis** (`.env` points `MARKBOOK_REDIS_URL` at
  `localhost:6380`). `docker compose -f infra/compose.dev.yml up -d redis` first.
- `tests/api/test_rate_limit.py` builds the app directly, so it needs the
  **compose Postgres** on `:5433` too (the other `tests/api`/`db`/`security`/`sync`
  suites use testcontainers and provide their own). Start `postgres` as well.

Also spotted while checking the migration head: `0014_device_identity_tokens`
(2026-12-24 D1 follow-up) sits above the `0011`–`0013` trio section 1 names as
"the three latest". It is the server-issued device-token piece — directly relevant
to the section 5 design note on device gating, and it was not part of last night's
`identity` review. The `identity` review should be re-visited against 0014, or
noted as covered when the following modules are scanned.

## 5. Scanned so far (findings + notes)

- **`identity/service.py`, `identity/repository.py`** — reviewed end to end. Device-gated login,
  refresh rotation + reuse detection, lockout, step-up, MFA, Super Admin protection all sound.
  One **design note (not a bug, confirm intent with the owner):** the login device gate keys a
  device to a *browser identity* (per-browser in the web client, per-machine on the desktop), and
  any valid school user who logs in from an approved browser is accepted — the token lives in the
  browser's shared storage. The `user_id` on the device row is the registration owner for
  management (revocation/approval), not an exclusive bank. This is consistent with "the gate stops
  stolen passwords from an unapproved browser", and a computer-lab (shared-machine) flow probably
  wants it this way. But if the pilot wants *strict* per-user device binding, the mint path in
  `login()` would need a `known.user_id == user.id` check. Flagged for the owner; no change made.
- Continued review pending (next: `sync`, `access`, `documents`, `grading`, `people`, `academic`).

## 5b. Scan completed — remaining modules (2026-12-27)

The overnight list is now finished: `sync`, `access`, `documents`, `grading`, `people`,
`academic` are all reviewed end to end. **Two real bugs were found and fixed** (verified
by tests, committed by the owner in `199a2b2`), plus a handful of notes. Nothing else
rises to a defect.

**Fixed — sync: a bad `value` on one push op crashed the whole batch (500).**
`sync/service.py` `_apply_op` parsed `Decimal(op.value)` *outside* the per-op
try/except, so a single non-numeric value (e.g. a client sending `"value": "not-a-number"`
for a result op) raised `decimal.InvalidOperation` and took the entire `/push` batch
down with a 500 — every op in the batch, good or bad, lost its outcome. This directly
violates the sync settlement contract (§11.3: applied/conflict/rejected/duplicate, one
op's failure must not kill the batch). **Fix:** the parse moved inside the handler and
returns `("rejected", {"detail": "value is not a decimal", "http_status": 422})`.
New test `test_non_numeric_value_settles_rejected_not_500` pushes one bad + one good op
in the same batch and asserts bad→rejected, good→applied (sync suite now 65/65).

**Fixed — documents: transcript download drew the rate-limit bucket twice.**
`documents/router.py` `download_document` called `require("transcripts.generate")` *from
inside the handler*, which re-ran the full `_authenticate` dependency chain — including
`check_user_rate_limit` — so a single download request consumed the default 600/300s
bucket twice. `dependency.py` carries an explicit warning that a non-sensitive route must
not draw the default bucket twice (it silently halves the configured limit). **Fix:**
same-handler re-check now uses the sanctioned pattern `grants = await load_grants(session,
actor.user_id)` + `authorize(grants, "transcripts.generate", actor=actor)` (the same
pattern access/router.py and identity's create_user use). `request` was dropped from the
signature. The existing security test `test_transcript_download_needs_transcripts_permission`
was extended with a rate-draw counter pinning `draws["default"] == 2` across two requests
(before the fix it would have been 4).

**Reviewed, clean:**
- **`sync/`** — router, service, repository, models, schemas. Per-op settlement already
  correct for the other failure modes; the `value` parse was the only hole. Push ops are
  validated against the client's own op list; ordering and RLS school scoping look right.
- **`access/`** — dependency, service, models, repository, router. Sanctioned patterns
  (load_grants + authorize) used correctly; route-coverage guard in place.
- **`documents/`** — service, render, storage, jobs, router. Storage keys from UUIDs
  (no path traversal), presigned downloads time-limited, uploads size/mime-checked
  server-side, render jobs segregated.
- **`grading/`** — service, jobs, router. Score/result logic sound; only cosmetic note
  below.
- **`people/`** — service, repository, router. Duplicate detection (block at 0.85,
  report at 0.6), server-side mime/size caps (10 MB) and the 20-document/1-passport cap,
  version discipline on update/archive/unarchive, `get_student_for_update` FOR UPDATE,
  storage keys from UUIDs, delete is reference-only (bytes stay — append-only).

**Notes (no change, conscious):**
- **`academic`** and **`people`** both use `require_any`/`require_with_scope` where a
  non-sensitive code is OR-ed with a sensitive one; the sensitive bucket (60/300s) is
  never applied to these routes. Every current caller passes non-sensitive codes, so this
  is latent, not live — flagged so a future route that adds a sensitive code re-checks.
- **`people` upload TOCTOU:** the 20-document cap is count-then-insert without a lock, so
  two truly concurrent uploads to the same student could each pass the count and land
  doc #21+. Harmless in the pilot (school admin, single operator) but worth a `FOR UPDATE`
  on the student row if the cap ever matters.
- **`people` storage-failure orphan:** if the storage `.put` fails after the DB row is
  flushed, the row stays with `storage_key`/`checksum` empty (doc listed with no bytes).
  Minor; append-only storage makes it low-stakes.
- **`grading` mojibake:** em-dashes in `grading/router.py` docstrings were cut/paste-
  mangled into replacement chars (cosmetic only).
- **`identity` vs 0014:** the migration note in section 4b stands — `identity` review was
  done before `0014_device_identity_tokens` landed; the device-token flow deserves a
  re-look (or a note) when convenient.

## 6. Files changed this session

| File | Change |
|---|---|
| `apps/api/tests/api/test_device_gating_api.py` | wrapped 2 long lines (E501) |
| 17 files (migrations `0011–0013`, routers/repos/services, 3 test files) | `ruff format` applied |
| `apps/api/src/app/platform/config.py` | JWT-secret strength validator (prod/staging gate) |
| `apps/api/tests/unit/test_config.py` | NEW — 5 tests for the validator |
| `apps/api/pyproject.toml` | pinned `asyncio_default_fixture_loop_scope` |
| `apps/api/src/app/sync/service.py` | non-numeric push `value` settles `rejected` (422) instead of 500ing the batch |
| `apps/api/tests/sync/test_sync_api.py` | NEW test — bad op rejected, good op still applied |
| `apps/api/src/app/documents/router.py` | download no longer double-draws the rate-limit bucket (`load_grants`+`authorize`) |
| `apps/api/tests/workflow/test_workflow_api.py` | extended — rate-draw counter pins 1 draw/request |
| `docs/handover_docs/13-overnight-log-2026-12-26.md` | this log (4b + 5b addenda) |

The two bug fixes + their tests were committed by the owner in `199a2b2`
("Enhance API security and code quality", 2026-12-27). The only tree change still
uncommitted is the `test_workflow_api.py` rate-draw extension (owner commits).

Nothing committed — the owner commits/pushes.
