"""System realm schemas — operator-facing request/response shapes."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SystemAlertItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    school_id: uuid.UUID | None
    at: datetime
    severity: str
    code: str
    details: dict | None
    seen: bool


class NewSystemAlertIn(BaseModel):
    """An operator-written notice/update-alert (internal system communication)."""

    school_id: uuid.UUID | None = None
    code: str = Field(default="system.notice", max_length=64)
    severity: Literal["info", "warning", "critical"] = "info"
    details: dict | None = None


class SchoolRegistryItem(BaseModel):
    """One school in the universal registry (operator's console list)."""

    id: uuid.UUID
    name: str
    created_at: datetime


class SchoolFootingOut(BaseModel):
    """A registered school's footprint (RLS-corrected per-school counts)."""

    device_count: int
    active_user_count: int


class NewSchoolIn(BaseModel):
    """Register a school into the universal system (operator's job)."""

    name: str = Field(min_length=1, max_length=255)
