"""Identity schemas — Pydantic request/response models (Phase 1)."""
# ruff: noqa: S105  # "bearer"/"basic" token_type literals are not secrets.

from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class LoginRequest(BaseModel):
    email: Annotated[str, Field(min_length=1, max_length=254)]
    password: Annotated[str, Field(min_length=1)]
    device_label: str | None = None
    device_platform: str | None = None
    # Round-1 D1: the client's stable per-browser identity. The login gate
    # requires it — a registered device may sign in, the first login under a
    # school with no active devices registers this identity, and any other
    # identity is rejected until approved in Devices.
    device_id: str | None = Field(default=None, max_length=64)
    # Round-1 D1 follow-up: the server-issued device token. A registered
    # device presents it as its sign-in credential. It is NULL while this
    # device has been approved but not yet completed a tokenized login, and
    # on the very first (bootstrap) login of a new school.
    device_token: str | None = Field(default=None, max_length=64)


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds
    user_id: UUID
    school_id: UUID
    requires_mfa: bool = False
    # Round-1 D1 follow-up: a freshly minted device token, present only when
    # this login completed the device's first tokenized sign-in (bootstrap or
    # first login after an administrator's approval). The client stores it and
    # presents it on every later login.
    device_token: str | None = None


class RefreshRequest(BaseModel):
    refresh_token: str


class RefreshResponse(BaseModel):
    access_token: str
    # The ROTATED refresh token — rotation invalidates the presented one, so
    # a client that never receives the replacement can only refresh once;
    # every later refresh trips reuse detection and revokes the family.
    refresh_token: str
    token_type: str = "bearer"


class MfaVerifyRequest(BaseModel):
    totp_code: Annotated[str, Field(pattern=r"^\d{6}$")]


class MfaSetupResponse(BaseModel):
    secret: str
    otpauth_uri: str


class ReauthRequest(BaseModel):
    """Step-up credential check (spec §7.1).

    `totp_code` is required at the service layer when the user has MFA
    enabled — declared optional here so the error can distinguish "MFA
    required" (401 MFA_REQUIRED) from "code wrong" (401).
    """

    password: Annotated[str, Field(min_length=1)]
    totp_code: Annotated[str | None, Field(pattern=r"^\d{6}$")] = None


class ReauthResponse(BaseModel):
    access_token: str
    expires_in: int
    token_type: str = "bearer"


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


class UserCreate(BaseModel):
    email: EmailStr
    username: Annotated[str, Field(min_length=2, max_length=50)]
    password: Annotated[str, Field(min_length=8, max_length=128)]  # hashed; never plaintext in resp
    full_name: Annotated[str, Field(min_length=1, max_length=150)] | None = None
    staff_no: Annotated[str, Field(min_length=1, max_length=50)] | None = None
    role_ids: list[UUID] = []
    is_super_admin: bool = False


class UserUpdate(BaseModel):
    email: EmailStr | None = None
    username: Annotated[str, Field(min_length=2, max_length=50)] | None = None
    full_name: Annotated[str, Field(min_length=1, max_length=150)] | None = None
    staff_no: Annotated[str, Field(min_length=1, max_length=50)] | None = None
    status: str | None = Field(default=None, pattern="^(active|suspended|deactivated)$")
    mfa_enabled: bool | None = None


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    school_id: UUID
    email: str
    username: str
    full_name: str | None = None
    staff_no: str | None = None
    is_super_admin: bool
    status: str
    mfa_enabled: bool
    failed_login_count: int
    locked_until: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


class UserListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    username: str
    full_name: str | None = None
    staff_no: str | None = None
    is_super_admin: bool
    status: str
    mfa_enabled: bool
    created_at: datetime


class UserStatusUpdate(BaseModel):
    status: Annotated[str, Field(pattern="^(active|suspended|deactivated)$")]


class UserPasswordChange(BaseModel):
    current_password: Annotated[str, Field(min_length=1)]
    new_password: Annotated[str, Field(min_length=8, max_length=128)]


# ---------------------------------------------------------------------------
# Sessions / Devices
# ---------------------------------------------------------------------------


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    device_id: UUID | None
    issued_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    ip: str | None
    user_agent: str | None


class DeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    label: str | None
    platform: str | None
    registered_at: datetime
    last_seen_at: datetime | None
    revoked_at: datetime | None
