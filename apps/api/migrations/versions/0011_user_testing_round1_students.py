"""0011_student_documents — student documents + view_details.

Round-1 student items (docs/handover_docs/12-user-testing-round1.md):

- `student_documents` table backing the "Enroll student" modal's uploads: a
  passport image plus up to 20 other documents (PDF or image), each with a
  description field (S3). Rows are immutable metadata references to bytes in
  object storage; the only deletion removes the reference (S3 object left in
  place — storage is append-only by convention).
- `students.view_details` permission gate for the student detail page (S4).
  The detail read (GET /students/{id}) moves behind this code while the
  roster list stays on `students.view`.
- NEW permissions are re-granted to the Super Admin role here: `authorize()`
  has no is_super_admin bypass, so a code added after 0002 would otherwise
  deny the Super Admin.

Revision ID: 0011_user_testing_round1_students
Revises: 0010_user_testing_round1
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

revision: str = "0011_student_documents"
down_revision: str | None = "0010_user_testing_round1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE TYPE studentdocumentkind AS ENUM ('passport', 'document')")
    op.execute(
        """
        CREATE TABLE student_documents (
            id           UUID PRIMARY KEY,
            school_id    UUID NOT NULL REFERENCES schools(id),
            student_id   UUID NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            kind         studentdocumentkind NOT NULL,
            file_name    VARCHAR(255) NOT NULL,
            description  VARCHAR(500),
            mime_type    VARCHAR(100) NOT NULL,
            size_bytes   BIGINT NOT NULL,
            checksum     VARCHAR(64) NOT NULL,
            storage_key  TEXT NOT NULL,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_student_documents_school_id ON student_documents (school_id)")
    op.execute(
        "CREATE INDEX ix_student_documents_student_id ON student_documents (student_id)"
    )
    op.execute("ALTER TABLE student_documents ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY student_documents_tenant_isolation ON student_documents "
        "USING (school_id = current_setting('app.school_id', true)::uuid)"
    )

    # New permission code (S4): detail read for the student detail page.
    op.execute(
        text(
            "INSERT INTO permissions (code, description) VALUES (:code, :desc) "
            "ON CONFLICT (code) DO NOTHING"
        ).bindparams(code="students.view_details", desc="View full student details and documents")
    )
    # Re-grant the new code to the school's Super Admin role so that role can
    # still do everything (authorize() has no SA bypass).
    op.execute(
        """
        INSERT INTO role_permissions (role_id, permission_code, scope_type)
        SELECT
            '00000000-0000-7000-8000-000000001001',
            code,
            'school'
        FROM permissions
        WHERE code = 'students.view_details'
        ON CONFLICT (role_id, permission_code) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_permissions WHERE permission_code = 'students.view_details'"
    )
    op.execute("DELETE FROM permissions WHERE code = 'students.view_details'")
    op.execute("DROP TABLE IF EXISTS student_documents")
    op.execute("DROP TYPE IF EXISTS studentdocumentkind")
