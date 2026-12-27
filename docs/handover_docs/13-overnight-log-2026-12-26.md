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

## 6. Files changed this session

| File | Change |
|---|---|
| `apps/api/tests/api/test_device_gating_api.py` | wrapped 2 long lines (E501) |
| 17 files (migrations `0011–0013`, routers/repos/services, 3 test files) | `ruff format` applied |
| `apps/api/src/app/platform/config.py` | JWT-secret strength validator (prod/staging gate) |
| `apps/api/tests/unit/test_config.py` | NEW — 5 tests for the validator |
| `apps/api/pyproject.toml` | pinned `asyncio_default_fixture_loop_scope` |

Nothing committed — the owner commits/pushes.
