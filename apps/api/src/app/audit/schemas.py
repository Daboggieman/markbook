"""Audit event read payloads (spec §6.6).

The audit list is the review surface over the append-only, hash-chained
event log. Chain-integrity fields (prev_hash/hash) and the caller IP are
not shipped — they are for the nightly verifier, not for the review page.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class AuditEventItem(BaseModel):
    id: UUID
    at: datetime
    actor_id: UUID | None
    action: str
    entity_type: str | None
    entity_id: UUID | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    reason: str | None
    request_id: str | None
