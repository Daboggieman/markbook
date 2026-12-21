"""Staff identity fields on users — searchable name and staff number.

Revision ID: 0009_user_staff_identity
Revises: 0008_session_prev_hash
Create Date: 2026-12-21

The owner's requirement (docs/handover_docs/11-ux-search-pagination.md): staff
must be searchable by name and by registration/ID number, the same as
students. Before this, a staff record in `users` carried only email/username
— there was no name and no staff number to search.

Adds:
- `users.full_name`  VARCHAR(150)  — display name (nullable; existing users).
- `users.staff_no`   VARCHAR(50)   — staff / registration number, unique
  within a school when present (nullable; partial unique index).

Both optional so existing accounts (admin, seeds, load users) migrate cleanly.
"""

from alembic import op

# revision identifiers
revision: str = "0009_user_staff_identity"
down_revision: str | None = "0008_session_prev_hash"


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN full_name VARCHAR(150)")
    op.execute("ALTER TABLE users ADD COLUMN staff_no VARCHAR(50)")
    op.execute(
        "CREATE UNIQUE INDEX ix_users_staff_no ON users (school_id, staff_no) "
        "WHERE staff_no IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_users_staff_no")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS staff_no")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS full_name")
