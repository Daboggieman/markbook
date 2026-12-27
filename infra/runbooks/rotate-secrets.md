# Runbook — Rotate secrets

Secrets are environment variables (`.env` in dev; the deployment's secret
manager in staging/prod). Rotation is a restart, never a migration. Never put
a secret in the repo; `.env` is gitignored.

## What rotates and when

| Secret | How it protects | Rotate when | Effect of rotation |
| --- | --- | --- | --- |
| `MARKBOOK_JWT_SECRET` | Access-token signing | Suspected leak; scheduled (≤ 90 days) | Outstanding access tokens fail signature → forced re-login (≤ 15 min impact). Refresh tokens are DB-hash + session-bound, so they keep working |
| Postgres `markbook_app` / `markbook_ops` passwords | DB roles | Suspected leak; staff change | Restart the API/worker after the role's password changes |
| `MARKBOOK_S3_SECRET_KEY` | Storage | Suspected leak | Apply to the API/worker env and the storage provider |
| Device keys | Reserved for offline re-auth (sync today authenticates by JWT + `x-device-id`) | If it ever starts being verified, on revocation | Not yet verified on the wire; rotation is a no-op today |

## Rotating the JWT secret (the one with app-visible impact)

1. Add the new value as `MARKBOOK_JWT_SECRET_PREVIOUS` and set
   `MARKBOOK_JWT_SECRET` to the new value — if the app supports dual-accept
   (it does not today); otherwise accept the forced re-login window.
2. Restart the API instances (rolling, one at a time — zero-downtime deploys
   per spec §15).
3. Verify: log in; the tokens verify; the health endpoint is green.
4. Users are logged out; refresh tokens keep working (session-bound), so the
   next API call mints a fresh access token silently.

## Rotating a DB role password

1. Change it in the database: `ALTER ROLE markbook_app PASSWORD '...'`.
2. Update `.env` (or the secret manager) for the API and the worker.
3. Restart both; verify `/health` reports database ok.

## After any rotation

- The audit trail needs no update (secrets never enter logs or events).
- Run the restore drill once against the new credentials if a DB role changed.
