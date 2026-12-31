# Markbook — Threat Model (reviewed 2026-12-04)

Source: spec §13, [`build_docs/08-security-and-operations.md`](build_docs/08-security-and-operations.md)
§13.1/§13.2. This is the review record the build docs promise: each threat walked against the
implementation as it stands on `markbook_phase_8`, with the evidence (the code that enforces
it) and the review verdict. Review before every production release.

**Verdict for this release: no known critical issues open.** The Phase 8 review found six
gaps, all closed in this phase (listed at the bottom). One accepted-risk item remains (§11.2
encryption at rest, ADR 006 — close or re-affirm before the pilot).

## STRIDE per attack surface

### Spoofing — "stolen password / stolen token"

| Threat | Mitigation | Evidence | Verdict |
| --- | --- | --- | --- |
| Password guessing | Argon2id (time 3, 64 MiB, par 4 — `MARKBOOK_ARGON2ID_*`), login throttle (5 failures → 15-min lockout, per email AND per IP, exponential backoff) | `identity/service.py`, `platform/throttling.py` | ✅ |
| Privileged account takeover | MFA (TOTP) mandatory for roles holding `results.publish`; re-auth (fresh credential check, 5-min window) for every sensitive route | `access/dependency.py require_reauth`, Phase 6 E2E | ✅ |
| Stolen access token | 15-min TTL, `token_version` checked against Redis on EVERY request — a logout or a password change revokes outstanding tokens instantly | `_authenticate` in `access/dependency.py` | ✅ |
| Stolen refresh token | Rotated on every use; the presented-old-token case revokes the whole session (reuse detection) | `identity/service.py refresh_access_token` | ✅ |
| Spoofed sync device | Per-device key shown once at registration; every push re-checks the device is active and owned by the actor | `sync/service.py _push_one`, `tests/sync` | ✅ |

### Tampering — "scores/documents changed without authority"

| Threat | Mitigation | Evidence | Verdict |
| --- | --- | --- | --- |
| Teacher writes another class's scores | Server-side `authorize` with assigned-scope on every route; Postgres RLS as the second wall; the route-coverage CI test forbids an unguarded route | `access/dependency.py`, `tests/security/`, `tests/api/test_route_coverage.py` | ✅ |
| Silent edit after submit | `INVALID_STATE_TRANSITION` once submitted; corrections create NEW document versions (`published_documents.version`), never overwrite | workflow service, Phase 6 E2E | ✅ |
| Result values changed in transit/at rest | TLS at the load balancer; `score_changes` ledger per cell; audit hash chain | Phase 3/5 | ✅ |
| Sync op replays a stale value | `base_version` checked server-side — a stale base returns the server's value+version as a `conflict` outcome, never an overwrite | `sync/service.py`, `tests/sync` | ✅ |

### Repudiation — "I didn't change that"

| Threat | Mitigation | Evidence | Verdict |
| --- | --- | --- | --- |
| Score change denied | `score_changes` (actor, time, old→new, reason) + tamper-evident `audit_events` with hash chain; the sync path writes `source=desktop_sync` and the resolution note into `reason` | Phase 3, 5, 7 | ✅ |
| Download denied | Every document download is audited (by kind, scoped) | `documents/router.py` | ✅ |

### Information disclosure

| Threat | Mitigation | Evidence | Verdict |
| --- | --- | --- | --- |
| Student data in logs | Allowlist scrubber drops password/token/PII keys from every structured log line | `platform/logging.py` | ✅ |
| Cross-tenant reads | RLS on every table + the tenant context set per transaction; RLS tests per phase | `platform/db.py`, `tests/security/` | ✅ |
| Unauthorised downloads | Scoped `authorize` per document kind; signed short-lived URLs from the storage seam | `documents/storage.py presigned_get` | ✅ |
| Lost laptop with cached desktop data | Device revocation wipes the store on first contact; minimal cache scope (§11.1); **encryption at rest: SQLCipher via the bundled build (ADR 007, closed 2026-12-08 — the file is unreadable without the key, proven by a Rust test; the residual risk = the key file's storage until the OS-keychain handoff)** | `src-tauri/tests/store_test.rs`, ADR 007 | ✅ (keychain handoff = the follow-up) |
| Desktop XSS exfiltrates the session | Tauri CSP set (`default-src 'self'`; connect-src limited to the API origins); the session lives in the shell, not localStorage on a random origin | `tauri.conf.json` | ✅ (hardened this phase) |

### Denial of service

| Threat | Mitigation | Evidence | Verdict |
| --- | --- | --- | --- |
| Login flood | Per-email AND per-IP counters with lockout + exponential backoff | `platform/throttling.py` | ✅ |
| Authenticated request flood | **Per-user budget (600 / 5 min) on EVERY authenticated route + a 60/5-min budget on sensitive permissions** — added this phase | `platform/throttling.check_user_rate_limit`, `tests/api/test_rate_limit.py` | ✅ (added) |
| Huge import body | CSV ceiling (~2 MB) at the schema; imports run as worker jobs | `assessment/schemas.py`, `assessment/jobs.py` | ✅ (ceiling added) |
| Heavy report generation | Reports/transcripts are worker jobs; the API never renders inline | `documents/service.py` | ✅ |

### Elevation of privilege

| Threat | Mitigation | Evidence | Verdict |
| --- | --- | --- | --- |
| Admin weakens Super Admin | Protected-role rules in the service layer + a DB trigger; `last_sa_protection` tests | `access/service.py`, `tests/api/test_last_sa_protection.py` | ✅ |
| Token self-upgrade | The token carries no permissions — every request re-reads grants from the DB | `access/dependency.py` | ✅ |

### Replay

| Threat | Mitigation | Evidence | Verdict |
| --- | --- | --- | --- |
| Resent sync batch | `idempotency_key` UNIQUE; the ledger replays the STORED result (never re-applies) | `sync_operations`, `tests/sync` | ✅ |
| Replayed create/transition POST | `Idempotency-Key` REQUIRED on every create/transition POST (authorized caller omitting it → 422); 24-h Redis dedupe on the four 202 long-ops + durable record for sync ops | `platform/idempotency.py`, tests/unit/test_idempotency.py, tests/api/test_idempotency_api.py | ✅ |

## §13.1 Controls checklist — status

| Control | Status |
| --- | --- |
| TLS/HSTS | ✅ terminated at the LB; HSTS set by the API when `environment != dev` (added this phase) |
| Secure cookies, strict CORS | ✅ bearer tokens (no cookies); CORS allowlist from `MARKBOOK_CORS_ORIGINS` (added this phase; dev default the Vite origin) |
| CSP on web | ✅ Tauri CSP set this phase; the web app is same-origin API calls only |
| Security headers | ✅ `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` on every response (added this phase) |
| Secrets from env | ✅; `.env` never tracked (verified across full git history, 2026-12-04); dev-only defaults documented |
| Secret scanning | ✅ manual sweep (this review); **pre-commit scanning not wired — staging gate** |
| Parameterised queries | ✅ SQLAlchemy everywhere; the audit trail's raw SQL is bound-parameterised |
| Pydantic validation + upload checks | ✅ every schema; CSV ceiling added this phase. **Virus scanning for imports: not wired — staging gate** (imports are CSV text, not binaries) |
| Rate limits | ✅ auth strict, sensitive moderate, global per-user default (completed this phase) |
| Log scrubbing | ✅ allowlist scrubber |
| Backups + restore drill | ✅ runbook + drill executed 2026-12-04 (RTO/RPO recorded in `infra/runbooks/restore-from-backup.md`) |
| Signed URLs + download audit + retention | ✅ audited downloads; **`retention.cleanup` job not built — the retention window is undefined by school policy; pilot gate** |
| Dependency/container scanning | ✅ pip-audit (API) + npm audit high/critical (web) in CI (added this phase); container image scanning — staging gate (no registry yet) |

## Gaps closed by this review (2026-12-04)

1. No security headers on the API → middleware added (`main.py`).
2. CORS hardcoded to the dev origin → `MARKBOOK_CORS_ORIGINS` setting.
3. No per-user rate limiting → global default + sensitive tier in Redis (`platform/throttling.py`), tested unit + over HTTP.
4. Unbounded CSV import body → 2 MB ceiling.
5. Tauri shell shipped `csp: null` → explicit CSP.
6. CI ran no dependency scanning, no web tests, and the OpenAPI gate was a stub → pip-audit + npm audit + web job + a working breakage checker (`scripts/check_openapi_breakage.py`).

## Open (accepted, owned)

- **Encryption at rest for the desktop cache** — ADR 006; close with SQLCipher or stronghold before the pilot ships to a school.
- **`retention.cleanup`** — blocked on the school's retention policy decision; wire the job when the policy exists.
- **Pre-commit secret scanning + container image scanning** — staging gates, not blocking the pilot checklist.
