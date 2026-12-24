"""Sync schemas — Pydantic request/response models (Phase 7, spec §11)."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

SCORE_STATUSES = ("entered", "missing", "absent", "exempt")


# ---------------------------------------------------------------------------
# Device lifecycle (§11.1)
# ---------------------------------------------------------------------------


class DeviceRegisterRequest(BaseModel):
    label: Annotated[str | None, Field(max_length=100)] = None
    platform: Annotated[str | None, Field(max_length=50)] = None


class DeviceRegisterResponse(BaseModel):
    """The per-device key is returned ONCE — the only delivery it gets."""

    device_id: uuid.UUID
    device_key: str  # hex of the 32 random bytes
    registered_at: datetime


class DeviceListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    label: str | None
    platform: str | None
    registered_at: datetime
    last_seen_at: datetime | None
    revoked_at: datetime | None
    # Round-1 D1: login-gate browsers carry an identity; `pending_approval`
    # marks a rejected login awaiting an administrator's approval.
    identity: str | None = None
    pending_approval: bool = False


# ---------------------------------------------------------------------------
# Push (§11.2/§11.3)
# ---------------------------------------------------------------------------


class SyncOpIn(BaseModel):
    """One offline operation as the client queued it (§11.2)."""

    idempotency_key: uuid.UUID
    op_type: Annotated[str, Field(pattern=r"^[a-z_.]+$", max_length=50)]
    assessment_id: uuid.UUID
    subject_enrolment_id: uuid.UUID
    component_key: Annotated[str, Field(min_length=1, max_length=50)]
    status: Annotated[str, Field(pattern=r"^(entered|missing|absent|exempt)$")]
    value: str | None = None
    base_version: int | None = None
    client_time: datetime | None = None
    # §11.4's resolution note: present on a CONFLICT RESOLUTION op (the user
    # picked a side); lands in score_changes.reason and the audit trail.
    reason: Annotated[str | None, Field(max_length=500)] = None


class SyncPushRequest(BaseModel):
    ops: Annotated[list[SyncOpIn], Field(min_length=1, max_length=500)]


class SyncOpResult(BaseModel):
    """Per-op outcome — persisted in sync_operations so retries replay it."""

    idempotency_key: uuid.UUID
    status: str  # applied | conflict | rejected | duplicate
    new_version: int | None = None
    server_value: str | None = None
    server_version: int | None = None
    detail: str | None = None


class SyncPushResponse(BaseModel):
    results: list[SyncOpResult]


# ---------------------------------------------------------------------------
# Bootstrap (§11.1 step 2) and pull (§11.5)
# ---------------------------------------------------------------------------


class BootstrapScore(BaseModel):
    component_key: str
    status: str
    value: str | None
    version: int


class BootstrapRow(BaseModel):
    subject_enrolment_id: uuid.UUID
    student_id: uuid.UUID
    student_name: str
    admission_no: str
    scores: dict[str, BootstrapScore]


class BootstrapAssessment(BaseModel):
    assessment_id: uuid.UUID
    class_id: uuid.UUID
    subject_id: uuid.UUID
    workflow_state: str
    template_version_id: uuid.UUID
    template_definition: dict[str, Any]
    rows: list[BootstrapRow]


class BootstrapResponse(BaseModel):
    device_id: uuid.UUID | None
    assessments: list[BootstrapAssessment]


class PullScore(BaseModel):
    assessment_id: uuid.UUID
    subject_enrolment_id: uuid.UUID
    component_key: str
    status: str
    value: str | None
    version: int
    updated_at: datetime


class PullTombstone(BaseModel):
    """A removed assignment — the client drops its cached data for it."""

    teacher_assignment_id: uuid.UUID
    session_id: uuid.UUID
    class_id: uuid.UUID
    subject_id: uuid.UUID


class PullResponse(BaseModel):
    since: str
    cursor: str
    scores: list[PullScore]
    tombstones: list[PullTombstone]
