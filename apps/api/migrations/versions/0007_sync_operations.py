"""Phase 7: Offline desktop sync — sync_operations ledger.

Revision ID: 0007_sync_operations
Revises: 0006_workflow_documents
Create Date: 2026-12-02

Phase 7 deliverables (spec §11, data model §6.4):
  - sync_operations: one row per sync op ever received — the durable record
    that makes retries return identical responses. `idempotency_key` is
    UNIQUE (the dedupe key; a re-pushed op returns the stored result with
    status `duplicate`, never re-applied). Statuses:
      applied   — the op mutated the score (result carries the new version)
      conflict  — the server score's version differed from base_version;
                  never overwritten (result carries the server state)
      rejected  — validation / state / permission failure (result carries why)
      duplicate — this idempotency_key was seen before; stored result replayed

`score_changes.source` already carries 'desktop_sync' (migration 0004's enum)
— no enum change needed here.

Conventions (spec §6): UUIDv7 PKs, timestamptz UTC, school_id NOT NULL +
leading index on every tenant table, RLS
`USING (school_id = current_setting('app.school_id', true)::uuid)`.
"""

from alembic import op

# revision identifiers
revision: str = "0007_sync_operations"
down_revision: str | None = "0006_workflow_documents"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE sync_operations (
            id              UUID PRIMARY KEY,
            school_id       UUID NOT NULL REFERENCES schools(id),
            device_id       UUID REFERENCES devices(id),
            user_id         UUID REFERENCES users(id),
            idempotency_key UUID NOT NULL,
            op_type         VARCHAR(50) NOT NULL,
            payload         JSONB NOT NULL,
            base_version    INT,
            status          VARCHAR(20) NOT NULL DEFAULT 'applied',
            result          JSONB,
            received_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            processed_at    TIMESTAMPTZ,
            CONSTRAINT chk_sync_operations_status
                CHECK (status IN ('applied', 'conflict', 'rejected', 'duplicate')),
            UNIQUE (idempotency_key)
        )
        """
    )
    op.execute("CREATE INDEX ix_sync_operations_school_id ON sync_operations (school_id)")
    op.execute(
        "CREATE INDEX ix_sync_operations_school_device "
        "ON sync_operations (school_id, device_id)"
    )

    op.execute("ALTER TABLE sync_operations ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY sync_operations_tenant_isolation ON sync_operations "
        "USING (school_id = current_setting('app.school_id', true)::uuid)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sync_operations")
