"""0016_system_realm — the universal system's alert box (Phase 8).

Owner brief 2026-12-29: markbook runs a UNIVERSAL system governing all
schools — the operator registers schools, approves their first device, and
sends notifications/update alerts; internal system communication lands here.
This starts it with `system_alerts`: the tenant-FREE alert/notice box the
nightly audit-chain job writes a break into (item 5) and the operator reads.

Deliberately NO RLS, unlike every tenant table: the governing realm is
cross-school by definition. Authorization is the application layer
(`require_system_admin` — the user must be `is_super_admin`), never the DB.
An alert may name a school (audit breaks are per-school) or be system-wide
(`school_id` NULL).

Columns: severity (info/warning/critical), code (`audit.chain_break`,
`system.notice`, ...), JSONB `details` carrying the operator-readable detail,
`seen` for an operator queued/ack pattern later.
"""

from alembic import op

revision = "0016_system_realm"
down_revision = "0015_assessment_template"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE system_alerts (
            id          UUID PRIMARY KEY,
            school_id   UUID REFERENCES schools(id),
            at          TIMESTAMPTZ NOT NULL DEFAULT (timezone('utc', now())),
            severity    VARCHAR(20)  NOT NULL DEFAULT 'info',
            code        VARCHAR(64)  NOT NULL,
            details     JSONB,
            seen        BOOLEAN      NOT NULL DEFAULT FALSE
        )
        """
    )
    op.execute("CREATE INDEX ix_system_alerts_at ON system_alerts (at DESC)")
    op.execute("CREATE INDEX ix_system_alerts_school_id ON system_alerts (school_id)")


def downgrade() -> None:
    op.execute("DROP TABLE system_alerts")
