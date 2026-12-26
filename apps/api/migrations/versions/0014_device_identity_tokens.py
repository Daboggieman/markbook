"""0014_device_identity_tokens — server-issued device credentials (D1 follow-up).

Round-1 D1 follow-up (owner decision 2026-12-24): devices are identified by a
**server-issued device token** in addition to the per-browser id. The token is
the secret a registered browser must present at login; the server stores only
its hash (`identity_token_hash`), never the raw value.

- `devices.identity_token_hash` BYTEA NULL — sha256 of the device token; NULL
  while a device has been approved but never completed a tokenized login (the
  token is minted and returned at that first completed login).
- Sync devices (Phase 7, `device_key` set) are untouched — they carry neither
  an identity nor a token.
"""

from alembic import op

revision = "0014_device_identity_tokens"
down_revision = "0013_device_gating"


def upgrade() -> None:
    op.execute("ALTER TABLE devices ADD COLUMN identity_token_hash BYTEA")


def downgrade() -> None:
    op.execute("ALTER TABLE devices DROP COLUMN identity_token_hash")
