"""Phase 8: reuse detection — keep the rotated-away refresh hash.

Revision ID: 0008_session_prev_hash
Revises: 0007_sync_operations
Create Date: 2026-12-18

Spec §7.1 + docs/handover_docs/07-security-notes.md ("Refresh token rotation and
reuse detection"): "If a **rotated** token is presented again (a replay), the
whole session family is revoked — not just the token."

Previously rotation OVERWROTE `refresh_token_hash`, so a replay of a
rotated-away token matched no row and read as INVALID_REFRESH — the family
revocation could never fire, and a stolen-then-rotated session stayed alive.

This migration adds `previous_refresh_token_hash`: rotation stores the
old current hash there, and a presented token matching the previous hash is
unambiguously a rotated-away replay (reuse) → REFRESH_REUSED + family revoke.

Nullable so existing sessions need no backfill (a token issued before this
column existed was never rotated under the new scheme's discipline).
"""

from alembic import op

# revision identifiers
revision: str = "0008_session_prev_hash"
down_revision: str | None = "0007_sync_operations"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE sessions ADD COLUMN previous_refresh_token_hash BYTEA"
    )
    op.execute(
        "CREATE INDEX ix_sessions_prev_refresh_hash "
        "ON sessions (previous_refresh_token_hash)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_sessions_prev_refresh_hash")
    op.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS previous_refresh_token_hash")
