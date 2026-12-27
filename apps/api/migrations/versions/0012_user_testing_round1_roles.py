"""0012_user_testing_round1_roles — preset roles + enrolments.create.

Round-1 user item (docs/handover_docs/12-user-testing-round1.md, U1):
"the Super Admin currently cannot meaningfully grant capabilities … Needs a
working role model the Super Admin can actually use." Owner decision
interviewed 2026-12-22: **Preset roles + custom** — ship ready-made roles
(Administrator, Teacher, Registrar/Bursar, Examiner/Reviewer…), each bundling
the right capabilities, PLUS custom role creation and per-user fine-tuning.

What this migration does:
- `roles.is_preset` marker so the UI can label the shipped roles and the API
  can protect them from accidental deletion (presets are not deletable; they
  are plain roles for assignment and renaming otherwise).
- `enrolments.create` — a dedicated enrol-student code so a Registrar can
  enrol students without the whole `academic.manage` bundle (which creates
  sessions, levels, classes, teacher assignments). The API gate on
  POST /enrolments becomes OR(academic.manage, enrolments.create).
- Re-grants the new code to every super-admin role (there is no is_super_admin
  bypass in authorize()).
- Seeds the four preset roles for every school that exists now, each with its
  permission bundle at 'school' scope. Roles are UNIQUE (school_id, name), so
  the seed is idempotent; existing custom roles keep their grants untouched.

Scope semantics: preset bundles are all 'school'-scope (the fine
'assigned'/'own' scoping is a later phase, not wired to teachers yet) — a
granted preset acts on the whole school, which is the post-cleanup model the
feedback expects.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0012_user_testing_round1_roles"
down_revision: str | None = "0011_student_documents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE roles ADD COLUMN is_preset BOOLEAN NOT NULL DEFAULT false")

    # New permission code for U1 (Registrar-grade enrolment without the whole
    # academic.manage bundle).
    op.execute(
        "INSERT INTO permissions (code, description) "
        "VALUES ('enrolments.create', 'Enrol students into classes and sections') "
        "ON CONFLICT (code) DO NOTHING"
    )

    # Re-grant the new code to every super-admin role (per school), since
    # authorize() has no is_super_admin bypass.
    op.execute(
        """
        INSERT INTO role_permissions (role_id, permission_code, scope_type)
        SELECT id, 'enrolments.create', 'school'
        FROM roles
        WHERE is_super_admin
        ON CONFLICT (role_id, permission_code) DO NOTHING
        """
    )

    # Seed the presets for every school that exists: one INSERT...SELECT per
    # preset (roles are UNIQUE (school_id, name)), then the same-preset roles
    # get their bundle. Idempotent: a conflict re-affirms is_preset only, and
    # every grant insert is ON CONFLICT DO NOTHING.
    presets: dict[str, tuple[str, list[str]]] = {
        "Administrator": (
            "Runs the school: users, student records, enrolment, results and reports",
            [
                "users.view",
                "users.create",
                "users.edit",
                "users.delete",
                "roles.view",
                "permissions.view",
                "students.view",
                "students.view_details",
                "students.create",
                "students.edit",
                "students.archive",
                "students.check-duplicates",
                "enrolments.create",
                "academic.view",
                "academic.manage",
                "assessments.view",
                "assessments.manage",
                "scores.view",
                "scores.edit",
                "results.process",
                "results.approve",
                "results.lock",
                "results.publish",
                "results.correct",
                "reports.view",
                "transcripts.generate",
                "audit_logs.view",
            ],
        ),
        "Teacher": (
            "Teaches classes: enters and submits scores, views students and reports",
            [
                "students.view",
                "students.view_details",
                "academic.view",
                "assessments.view",
                "assessments.manage",
                "scores.view",
                "scores.enter",
                "scores.edit",
                "scores.submit",
                "reports.view",
            ],
        ),
        "Registrar": (
            "Admissions and records: creates and enrols students, compiles records",
            [
                "users.view",
                "students.view",
                "students.view_details",
                "students.create",
                "students.edit",
                "students.archive",
                "students.check-duplicates",
                "enrolments.create",
                "academic.view",
                "reports.view",
            ],
        ),
        "Examiner": (
            "Manages assessments, reviews scores, publishes results",
            [
                "academic.view",
                "assessments.view",
                "assessments.manage",
                "scores.view",
                "scores.review",
                "results.process",
                "results.approve",
                "results.lock",
                "results.publish",
                "reports.view",
                "transcripts.generate",
            ],
        ),
    }

    for name, (description, codes) in presets.items():
        # Interpolates only the fixed preset constants above — no external
        # input, so the S608 string-built-SQL flag is a false positive here.
        op.execute(
            f"INSERT INTO roles (id, school_id, name, is_super_admin, is_preset, description) "  # noqa: S608
            f"SELECT gen_random_uuid(), id, '{name}', false, true, '{description}' "
            f"FROM schools "
            f"ON CONFLICT (school_id, name) DO UPDATE SET is_preset = EXCLUDED.is_preset"
        )
        op.execute(
            f"INSERT INTO role_permissions (role_id, permission_code, scope_type) "  # noqa: S608
            f"SELECT role.id, c.code, 'school' FROM roles AS role "
            f"CROSS JOIN (VALUES {', '.join(f"('{c}')" for c in codes)}) AS c(code) "
            f"WHERE role.name = '{name}' ON CONFLICT (role_id, permission_code) DO NOTHING"
        )


def downgrade() -> None:
    op.execute(
        "DELETE FROM roles WHERE is_preset "
        "AND NOT EXISTS (SELECT 1 FROM user_roles WHERE role_id = roles.id)"
    )
    op.execute("ALTER TABLE roles DROP COLUMN is_preset")
    op.execute("DELETE FROM role_permissions WHERE permission_code = 'enrolments.create'")
    op.execute("DELETE FROM permissions WHERE code = 'enrolments.create'")
