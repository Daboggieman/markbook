# Testing notes — how to test Markbook and what the gates are

The testing strategy is in [`../build_docs/05-testing-strategy.md`](../build_docs/05-testing-strategy.md).
This file records how the test infrastructure is wired and what the golden examples prove.

## The golden examples

These are the first tests written, and they never change. They are the spec's worked example
from [`../build_docs/04-core-engine-specs.md`](../build_docs/04-core-engine-specs.md) §9.3,
turned into assertions.

| Student | CA1 | CA2 | Test | Exam | Expected total | Expected grade |
| --- | --- | --- | --- | --- | --- | --- |
| Ada | 8 | 7 | 15 | 48 | 78 | A |
| Bayo | 6 | 5 | 12 | 40 | 63 | B |
| Chidi | 5 | 4.5 | 9 | 31 | 50 (49.5 HALF_UP) | C |
| Dara | 9 | absent | 18 | 52 | 79 | A |
| Efe | 7 | 6 | exempt | 45 | 73 (renormalised) | A |

Plus boundary tests: 39 → F, 40 → E, 44 → E, 45 → D, 69 → B, 70 → A, 100 → A.
Plus policy combinations: absent `treat_zero` vs `exclude_and_renormalise`,
exempt, missing `block` / `treat_zero` / `flag_incomplete`.

These are in `apps/api/src/app/grading/engine/test_engine.py` (Phase 4).

## Testcontainers for DB tests

Repository and RLS tests run against a real Postgres via
[testcontainers-python](https://testcontainers.com/modules/postgresql/). A `conftest.py` fixture
spins up a container per test session, runs migrations, and tears it down. Do not mock the
database.

## Authorization matrix tests

A parametrised test iterates the permission/scope matrix. It is in `tests/security/` and
runs against a real DB (not mocked — RLS must be tested against Postgres, not a mock). The
matrix:

- Teacher A cannot read or write teacher B's class or subject.
- Teacher A cannot read or write their own class if their assignment does not cover that subject.
- Admin with `school` scope can read/write any record.
- Super Admin can do anything normal admins can, plus demote/manage Super Admin protections.

## Route-coverage guard

A CI test (Phase 1) iterates all FastAPI routes registered at startup, checks each has either
`require(...)` or `@public`, and fails if any route is uncovered. This is the enforcement
mechanism for rule 3 in
[`../build_docs/10-coding-agent-rules.md`](../build_docs/10-coding-agent-rules.md). It runs on
every push.

## Sync test scenarios

Two layers, per §14:

- **Server** (`apps/api/tests/sync/test_sync_api.py`, 14 tests, real DB): duplicate op
  replay, retry-after-timeout (identical response from the ledger), conflict (server value +
  version returned, never overwritten), revoked device (`DEVICE_REVOKED`), no device,
  unassigned assessment, locked assessment, mixed-batch independence, device key shown
  once, foreign-device revoke 404, bootstrap scope, pull cursor walk + stop + new-changes.
- **Client** (`apps/web/src/test/`): the sync engine's 11 vitest tests (queue collapse,
  conflict mine/server, wipe on DEVICE_REVOKED and on 403 pull, cursor advance), the offline
  score sheet's 3 (cache render, op queue, disabled transitions), DevicesPage's 4.

## Verification commands (as actually run; from the repo root)

```bash
# API (venv lives at apps/api/.venv)
cd apps/api
.venv/bin/ruff check src ../worker tests
.venv/bin/mypy src/app                      # the whole app, not just strict modules
.venv/bin/pytest tests/ -q                  # 261 passed as of 2026-12-04 (needs the dev
                                            #   compose stack up: docker compose -f
                                            #   infra/compose.dev.yml up -d postgres redis)

# Web (from apps/web)
npm run test                                # vitest: 51 passed
npm run build                               # tsc + vite

# OpenAPI contract
.venv/bin/python scripts/dump_openapi.py    # regenerate; the web client is built from it
```

There is no `check-openapi-breakage` CI tool — the contract is guarded by regenerating the
client (`packages/api-client`) and the web build's tsc pass against it.

## Coverage

No coverage gate is wired (`pyproject.toml` has no fail-under). Measured app-wide coverage
runs ~78% but **that number is an artifact** — the Phase 6 close found the tracer claiming
executed code unexecuted (editable-install interaction; see
[`09-phase-acceptance.md`](09-phase-acceptance.md) Phase 6 notes). Do not trust or gate on
coverage numbers from the editable install; re-measure from a clean install or CI first.
