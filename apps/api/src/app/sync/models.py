"""Sync module — SQLAlchemy models (Phase 7).

Mirrors migrations/versions/0007_sync_operations.py. Data model §6.4,
protocol spec §11.

`sync_operations` is append-only per idempotency_key: one row per op ever
received, the status stamped when processed, the stored result replayed on
re-push (spec §11.3's retry-identical contract). `score_changes.source`
carries 'desktop_sync' for applied ops (the enum has held the value since
migration 0004).
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.people.models import uuid7
from app.platform.models import Base

SYNC_OP_STATUSES = ("applied", "conflict", "rejected", "duplicate")
SYNC_OP_TYPES = ("score.upsert",)


class SyncOperation(Base):
    """One sync op ever received, with its durable result."""

    __tablename__ = "sync_operations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid7)
    school_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("schools.id"), nullable=False
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id"), nullable=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    idempotency_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    op_type: Mapped[str] = mapped_column(String(50), nullable=False)
    # payload: the raw op as pushed ({"assessment_id","subject_enrolment_id",
    # "component_key","status","value","base_version","client_time"} spec §11.2)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="applied")
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # UNIQUE (idempotency_key) lives in the migration — the dedupe contract.
