"""System realm models — the universal system's tenant-free tables (Phase 8).

The governing realm is deliberately OUTSIDE the tenant/RLS contract (see
`migrations/versions/0016_system_realm.py`): the `app` role's RLS on every
tenant table pins a session to ONE school, which would make a cross-school
console impossible. Authorization here is `require_system_admin`
(`users.is_super_admin`) at the application layer only.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.platform.models import Base


class SystemAlert(Base):
    """One operator-facing alert/notice in the universal system's box.

    Written by the nightly audit-chain job on a break (code
    `audit.chain_break`, per broken school), and by the operator for
    notifications/update alerts (`system.notice`, ...). `school_id` names the
    school when the alert is about one, else NULL for system-wide.
    """

    __tablename__ = "system_alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    school_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("schools.id"), nullable=True
    )
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    severity: Mapped[str] = mapped_column(String(20), nullable=False, default="info")
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    details: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    seen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
