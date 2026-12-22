"""0010_user_testing_round1 — user-testing round-1 academic changes.

Three schema changes from docs/handover_docs/12-user-testing-round1.md:

1. educational_levels gains updated_at + version (optimistic locking for the
   new PATCH /levels — free edit/delete, owner decision 2026-12-22).
2. class_subjects gains a nullable section_id: NULL = whole class, set =
   that section only (owner decision: sections A/B of a class may offer
   different subjects — A5). The old UNIQUE (class_id, subject_id) is
   replaced by UNIQUE (class_id, subject_id, section_id) NULLS NOT DISTINCT
   so that (class, subject, NULL) stands for "whole class", and the same
   subject may be offered to two different sections independently but never
   twice to the same section (nor once whole-class and once to a section).
3. class_subjects gets an index on section_id (lookup by class+section).

Revision ID: 0010_user_testing_round1
Revises: 0009_user_staff_identity
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_user_testing_round1"
down_revision: str | None = "0009_user_staff_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE educational_levels
            ADD COLUMN updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            ADD COLUMN version      INTEGER   NOT NULL DEFAULT 1
        """
    )
    op.execute(
        """
        ALTER TABLE class_subjects
            ADD COLUMN section_id UUID
        """
    )
    op.execute("ALTER TABLE class_subjects DROP CONSTRAINT class_subjects_class_id_subject_id_key")
    op.execute(
        """
        ALTER TABLE class_subjects
            ADD CONSTRAINT class_subjects_class_subject_section_key
            UNIQUE NULLS NOT DISTINCT (class_id, subject_id, section_id)
        """
    )
    op.execute("CREATE INDEX ix_class_subjects_section_id ON class_subjects (section_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_class_subjects_section_id")
    op.execute(
        "ALTER TABLE class_subjects DROP CONSTRAINT class_subjects_class_subject_section_key"
    )
    op.execute(
        "ALTER TABLE class_subjects ADD CONSTRAINT class_subjects_class_id_subject_id_key "
        "UNIQUE (class_id, subject_id)"
    )
    op.execute("ALTER TABLE class_subjects DROP COLUMN section_id")
    op.execute("ALTER TABLE educational_levels DROP COLUMN updated_at, DROP COLUMN version")
