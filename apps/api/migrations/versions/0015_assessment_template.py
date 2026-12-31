"""0015_assessment_template_optional — assessments may exist without a template.

Owner brief 2026-12-27: creating an assessment must not COMPEL choosing a
scoring template — an assessment can be created first and have a template
attached later. Until then its score sheet is empty and entering/importing
scores is refused with a clear message (the grid is template-driven).

- `assessments.template_version_id` drops NOT NULL. Existing rows keep their
  template; the FK is unchanged.
"""

from alembic import op

revision = "0015_assessment_template"
down_revision = "0014_device_identity_tokens"


def upgrade() -> None:
    op.execute("ALTER TABLE assessments ALTER COLUMN template_version_id DROP NOT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE assessments ALTER COLUMN template_version_id SET NOT NULL")
