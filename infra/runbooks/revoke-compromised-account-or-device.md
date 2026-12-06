# Runbook — Revoke a compromised account or device

Per spec §7 (account lifecycle) and §11.1 step 4 (device revocation wipe).
Every step here is audit-worthy — the actions themselves are audited API
calls, not SQL.

## Revoking a compromised DEVICE (stolen/lost laptop)

1. Sign in as an admin (or the device's owner) → the web app's Devices page
   (`/devices`): find the device by label/platform, press Revoke. This is
   `POST /api/v1/auth/devices/{id}/revoke` — audited.
2. The device's next contact (any push, bootstrap, or pull) gets
   `DEVICE_REVOKED` (push) or a 403 (pull) → **the local store wipes
   completely**: cache, pending ops, meta, device identity (§11.1 step 4,
   engine-tested).
3. If the device never contacts the server again, the local data persists on
   the hardware — encryption at rest is the backstop (ADR 006; open).
4. The owner re-registers from the new device: a fresh per-device key shown
   once; the old device's key stays revoked.

## Revoking a compromised ACCOUNT (stolen password / insider)

1. **Kill outstanding tokens first** (the fastest containment):
   `POST /api/v1/auth/logout` from the account, or — for admin action — bump
   the user's `token_version` (the tokens carry it; `_authenticate` rejects
   any mismatch instantly). There is no admin-force-logout endpoint today;
   the SQL bump is the manual path:
   `UPDATE users SET token_version = token_version + 1 WHERE id = '...';`
   (scoped to the school; run as the ops role).
2. **Rotate the password** on behalf of the user (or let them, post-reset).
3. **Revoke their devices** (above) — a stolen password often means a
   registered device must also go.
4. **Disable the account** if compromise is confirmed:
   the `users` table has no `disabled` column — use
   `DELETE FROM user_roles WHERE user_id = '...';` to strip permissions, or
   `UPDATE users SET password_hash = ''` to lock out login (Argon2id never
   matches an empty hash). Prefer stripping roles: it preserves the audit
   trail's actor linkage.
5. **Verify**: the account cannot log in; its tokens fail on the version
   bump; its devices show revoked on the Devices page.
6. **Review the audit trail** (`GET /api/v1/audit/logs` filtered by the
   actor) for what the account did while compromised; check
   `score_changes` for out-of-scope edits.

## MFA loss (locked out legitimately)

Re-enrolment is the recovery path — `POST /auth/mfa/setup` + verify. If the
user cannot sign in at all (TOTP lost, recovery codes lost), follow the
account-revocation path above, then re-grant roles after re-enrolment.
