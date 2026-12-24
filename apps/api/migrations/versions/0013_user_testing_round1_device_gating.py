"""0013_user_testing_round1_device_gating — login from registered devices only.

- `devices.identity` — the client's stable per-browser UUID, set by the login
  gate (round-1 D1). The first login under a school with NO active devices
  registers that browser; any later unknown browser is recorded as
  `pending_approval` and its login is rejected until an administrator
  approves it in the Devices screen.
- `devices.pending_approval` — a rejected login request awaiting approval.
- `devices.manage` — new permission code; granted to every Super Admin role
  and the Administrator preset (authorize() has no super-admin bypass, so an
  explicit grant is the working wiring, as for enrolments.create in 0012).
"""

from alembic import op

revision = "0013_user_testing_round1_device_gating"
down_revision = "0012_user_testing_round1_roles"


def upgrade() -> None:
    op.execute("ALTER TABLE devices ADD COLUMN identity VARCHAR(64)")
    op.execute(
        "ALTER TABLE devices ADD COLUMN pending_approval BOOLEAN NOT NULL DEFAULT false"
    )
    # A browser identity is registered at most once per school.
    op.execute(
        "CREATE UNIQUE INDEX ux_devices_school_identity ON devices (school_id, identity) "
        "WHERE identity IS NOT NULL"
    )

    # Permission catalogue: approve/revoke the school's registered devices.
    op.execute(
        "INSERT INTO permissions (code, description) "
        "VALUES ('devices.manage', "
        "'Approve or revoke the school\\'s registered devices') "
        "ON CONFLICT (code) DO NOTHING"
    )
    op.execute(
        "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
        "SELECT id, 'devices.manage', 'school' FROM roles WHERE is_super_admin "
        "ON CONFLICT (role_id, permission_code) DO NOTHING"
    )
    op.execute(
        "INSERT INTO role_permissions (role_id, permission_code, scope_type) "
        "SELECT role.id, 'devices.manage', 'school' FROM roles AS role "
        "WHERE role.name = 'Administrator' AND role.is_preset "
        "ON CONFLICT (role_id, permission_code) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ux_devices_school_identity")
    op.execute("ALTER TABLE devices DROP COLUMN identity")
    op.execute("ALTER TABLE devices DROP COLUMN pending_approval")
    op.execute("DELETE FROM role_permissions WHERE permission_code = 'devices.manage'")
    op.execute("DELETE FROM permissions WHERE code = 'devices.manage'")
