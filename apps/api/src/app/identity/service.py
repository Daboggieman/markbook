"""Identity service — authentication business logic (Phase 1).

Owns: login (with throttling + lockout), JWT access tokens, refresh rotation
with reuse detection, logout, session revocation, MFA (TOTP), re-auth step-up.

Rules (spec §7.1):
  - Argon2id password hashing (tuned params in config).
  - Access token: short-lived JWT (10–15 min) with sub, school_id,
    token_version, session_id.
  - Refresh token: opaque random value, stored hashed, rotated on every use.
  - Refresh reuse revokes the whole session family.
  - Login throttling: Redis counters per (email, IP) and per IP, exponential
    backoff plus `locked_until`.
  - MFA: TOTP, mandatory for Super Admin and privileged roles.
"""

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pyotp
from passlib.context import CryptContext
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.schemas import EffectivePermission, UserProfileResponse
from app.identity.models import Device, Session, User
from app.identity.repository import IdentityRepository
from app.identity.schemas import LoginResponse, MfaSetupResponse, RefreshResponse
from app.identity.tokens import create_access_token, generate_refresh_token, hash_refresh_token
from app.platform.config import get_settings
from app.platform.errors import (
    ACCOUNT_LOCKED,
    ACCOUNT_NOT_ACTIVE,
    CONFLICT,
    DEVICE_NOT_REGISTERED,
    INVALID_CREDENTIALS,
    INVALID_REFRESH,
    MFA_REQUIRED,
    NOT_FOUND,
    REFRESH_REUSED,
    SESSION_EXPIRED,
    ProblemError,
)
from app.platform.pagination import Cursor

# Argon2id password hashing (spec §7.1); parameters come from config.
# Declared AFTER the PasswordContext class: a module-level forward reference
# (`"PasswordContext" | None`) evaluates eagerly on Python ≤3.12 and raises.


class PasswordContext:
    """Argon2id hashing tuned from config (verify_and_update rehashes lazily)."""

    def __init__(self) -> None:

        settings = get_settings()
        self._ctx = CryptContext(
            schemes=["argon2"],
            deprecated="auto",
            argon2__time_cost=settings.argon2id_time_cost,
            argon2__memory_cost=settings.argon2id_memory_cost,
            argon2__parallelism=settings.argon2id_parallelism,
        )

    def hash(self, password: str) -> str:
        return self._ctx.hash(password)

    def verify(self, password: str, password_hash: str) -> bool:
        try:
            return self._ctx.verify(password, password_hash)
        except Exception:
            return False

    def needs_rehash(self, password: str, password_hash: str) -> bool:
        return self._ctx.needs_update(password_hash)


_pwd_context: PasswordContext | None = None


def _password_context() -> PasswordContext:
    global _pwd_context
    if _pwd_context is None:
        _pwd_context = PasswordContext()
    return _pwd_context


def hash_password(password: str) -> str:
    return _password_context().hash(password)


def verify_password(plain: str, password_hash: str) -> bool:
    return _password_context().verify(plain, password_hash)


# ---------------------------------------------------------------------------
# Identity service
# ---------------------------------------------------------------------------


class IdentityService:
    """Auth business logic. One instance per request."""

    def __init__(self, session: AsyncSession) -> None:
        self._s = session
        self._repo = IdentityRepository(session)

    # ---- login ------------------------------------------------------------

    async def login(
        self,
        *,
        school_id: uuid.UUID,
        email: str,
        password: str,
        ip: str | None = None,
        user_agent: str | None = None,
        device_label: str | None = None,
        device_platform: str | None = None,
        device_id: str | None = None,
        device_token: str | None = None,
    ) -> tuple[LoginResponse, Session]:
        """Authenticate and create a session. Raises ProblemError on failure."""
        from app.platform.throttling import check_login_throttle, record_login_failure

        await check_login_throttle(email=email, ip=ip)

        user = await self._repo.get_user_by_email(school_id, email)
        if user is None:
            # Same response shape as wrong password — no user enumeration.
            await record_login_failure(email=email, ip=ip)
            raise ProblemError(INVALID_CREDENTIALS, "Invalid email or password", status=401)

        if user.locked_until and user.locked_until > datetime.now(UTC):
            raise ProblemError(
                ACCOUNT_LOCKED,
                "Account temporarily locked due to failed logins; try later",
                status=423,
            )

        if not _password_context().verify(password, user.password_hash):
            await self._repo.record_failed_login(user.id)
            await record_login_failure(email=email, ip=ip)
            raise ProblemError(INVALID_CREDENTIALS, "Invalid email or password", status=401)

        if user.status != "active":
            raise ProblemError(ACCOUNT_NOT_ACTIVE, f"Account status is '{user.status}'", status=403)

        # Lockout from too many consecutive failures.
        settings = get_settings()
        if user.failed_login_count >= settings.login_max_failures:
            locked_until = datetime.now(UTC) + timedelta(seconds=settings.login_lockout_seconds)
            await self._repo.lock_user(user.id, locked_until)
            raise ProblemError(ACCOUNT_LOCKED, "Too many failed logins", status=423)

        await self._repo.reset_failed_logins(user.id)

        # Round-1 D1 — login from registered devices only.
        #
        # A device is identified two ways at once (owner decision 2026-12-24):
        #   * `device_id`  — the stable per-device identity (lookup key, shown
        #                     truncated in Devices);
        #   * `device_token` — a server-issued secret the device presents as
        #                     its credential. Only its SHA-256 is stored.
        # A registered (non-revoked, non-pending) device with both present AND
        # matching can sign in. The FIRST login under a school with no active
        # devices registers its device AND mints its token (the owner's
        # bootstrap ruling). The school's SUPER ADMIN self-bootstraps too
        # (owner ruling 2026-12-27): the admin is the approval authority, so a
        # leftover active device — a sync seed, an E2E device, any other
        # browser — must never lock the school's own root out of its school.
        # This closes the bootstrap deadlock where the only approver of a
        # pending admin browser is the admin, who cannot sign in to approve
        # it. Any other unknown device is rejected and recorded pending for an
        # administrator to approve in Devices; the token is minted at that
        # device's first login after approval. The gate runs after credential
        # checks (so it never leaks whether an email exists) and before any
        # session is created (a rejected device gets nothing).
        identity = (device_id or "").strip() or None
        token = (device_token or "").strip() or None
        if identity is None:
            raise ProblemError(
                DEVICE_NOT_REGISTERED,
                "No device identity was sent with this sign-in. Sign in from a registered device.",
                status=403,
            )

        known = await self._repo.get_device_by_identity(user.school_id, identity)
        minted_token: str | None = None

        if known is None:
            fresh_school = not await self._repo.any_active_device(user.school_id)
            if fresh_school or user.is_super_admin:
                # Bootstrap: the first login under a school with no active
                # devices registers its device and mints its token; a super
                # admin's unknown browser self-registers the same way even
                # when other devices exist (owner ruling 2026-12-27).
                label = "First login device" if fresh_school else "Super admin self-bootstrap"
                device = await self._repo.create_device(
                    Device(
                        user_id=user.id,
                        school_id=user.school_id,
                        identity=identity,
                        platform=device_platform,
                        label=label,
                    )
                )
                minted_token = await self._mint_device_token(device)
            else:
                await self._repo.create_pending_device(user.school_id, user.id, identity)
                # The login route (tenant_session) rolls back when we raise,
                # so commit the pending record FIRST — otherwise the rejected
                # device would never surface in Devices for an administrator
                # to approve (same pattern as the refresh-reuse
                # `_revoke_family_and_persist`).
                await self._s.commit()
                raise ProblemError(
                    DEVICE_NOT_REGISTERED,
                    "This browser is not yet approved for this school. Have "
                    "an administrator approve it under Devices, then sign in "
                    "again.",
                    status=403,
                )
        elif known.revoked_at is not None:
            raise ProblemError(
                DEVICE_NOT_REGISTERED,
                "This device was revoked and can no longer sign in. Have an "
                "administrator register it again under Devices.",
                status=403,
            )
        elif known.pending_approval:
            if user.is_super_admin:
                # A pending device of the school's super admin self-approves
                # (owner ruling 2026-12-27): the admin is the approver, so a
                # pending row stuck on an admin who cannot sign in — e.g. a
                # row recorded before this ruling — is resolved by trusting
                # the root. Flipped to active and minted like an approved
                # device's first login.
                known.pending_approval = False
                minted_token = await self._mint_device_token(known)
            else:
                raise ProblemError(
                    DEVICE_NOT_REGISTERED,
                    "This browser is not yet approved for this school. Have an "
                    "administrator approve it under Devices, then sign in again.",
                    status=403,
                )
        else:
            # Active device. First tokenized login (approved, never signed in
            # with a token yet) mints the token; afterwards the presented
            # token must match the stored hash.
            if known.identity_token_hash is None:
                minted_token = await self._mint_device_token(known)
            elif token is None or not hmac.compare_digest(
                hashlib.sha256(token.encode()).digest(), known.identity_token_hash
            ):
                raise ProblemError(
                    DEVICE_NOT_REGISTERED,
                    "This device is registered, but its sign-in credential is "
                    "missing or wrong — browser data may have been cleared. "
                    "Use a device that still has its credential, or have an "
                    "administrator approve this one again under Devices.",
                    status=403,
                )
            await self._repo.touch_device(known)

        refresh_token = generate_refresh_token()
        session = Session(
            id=uuid.uuid4(),
            school_id=user.school_id,
            user_id=user.id,
            refresh_token_hash=hash_refresh_token(refresh_token),
            expires_at=datetime.now(UTC) + timedelta(seconds=settings.refresh_token_ttl_seconds),
            ip=ip,
            user_agent=user_agent,
        )
        await self._repo.create_session(session)

        access_token, ttl = create_access_token(
            user_id=user.id,
            school_id=school_id,
            token_version=user.token_version,
            session_id=session.id,
        )
        return (
            LoginResponse(
                access_token=access_token,
                refresh_token=refresh_token,
                expires_in=ttl,
                user_id=user.id,
                school_id=school_id,
                requires_mfa=user.mfa_enabled,
                device_token=minted_token,
            ),
            session,
        )

    async def _mint_device_token(self, device: Device) -> str:
        """Issue a fresh device token, storing only its SHA-256.

        The raw token is returned (the client stores it and presents it on
        later logins) and is never written to the database — the stored hash
        is what login verifies."""
        raw = secrets.token_urlsafe(32)
        await self._repo.store_identity_token_hash(device, hashlib.sha256(raw.encode()).digest())
        return raw

    # ---- refresh ----------------------------------------------------------

    async def _revoke_family_and_persist(self, session: Session) -> None:
        """Revoke the user's whole session family and bump token_version,
        then COMMIT — the caller raises right after, and the refresh router
        commits only on the success path, so without this commit the
        revocation would roll back with the error and defeat the reuse
        control entirely."""
        await self._repo.revoke_all_user_sessions(session.user_id)
        await self._repo.increment_token_version(session.user_id)
        await self._s.commit()

    async def refresh(
        self,
        refresh_token: str,
        *,
        ip: str | None = None,
    ) -> RefreshResponse:
        """Rotate the refresh token; detect reuse of an already-rotated one.

        Reuse detection (spec §7.1): rotation carries the old hash forward in
        `previous_refresh_token_hash`. A presented token that matches the
        PREVIOUS hash was already rotated away — a stolen-token replay — so
        the whole session family is revoked and token_version is bumped so
        outstanding access tokens die within one cache TTL. (The client
        contract in 07-security-notes.md is to treat any reuse response as
        "log in again from scratch".)
        """
        token_hash = hash_refresh_token(refresh_token)
        session = await self._repo.get_session_by_refresh_hash(token_hash)

        if session is None:
            # Not the current token — probe the rotated-away hash: reuse.
            session = await self._repo.get_session_by_prev_refresh_hash(token_hash)
            if session is None:
                raise ProblemError(INVALID_REFRESH, "Invalid refresh token", status=401)
            await self._revoke_family_and_persist(session)
            raise ProblemError(
                REFRESH_REUSED,
                "Refresh token reuse detected; session revoked",
                status=401,
            )

        if session.revoked_at is not None:
            # Already-revoked session presented again → revoke family too.
            await self._revoke_family_and_persist(session)
            raise ProblemError(
                REFRESH_REUSED, "Refresh token reuse detected; session revoked", status=401
            )

        if session.expires_at < datetime.now(UTC):
            raise ProblemError(SESSION_EXPIRED, "Session expired", status=401)

        user = await self._repo.get_user_by_id(session.user_id)
        if user is None or user.status != "active":
            raise ProblemError(ACCOUNT_NOT_ACTIVE, "Account is not active", status=403)

        # Rotate: carry the old hash forward as the reuse canary, then
        # replace it with the new token's hash (reuse detection, §7.1).
        new_refresh = generate_refresh_token()
        session.previous_refresh_token_hash = session.refresh_token_hash
        session.refresh_token_hash = hash_refresh_token(new_refresh)
        session.issued_at = datetime.now(UTC)
        session.expires_at = datetime.now(UTC) + timedelta(
            seconds=get_settings().refresh_token_ttl_seconds
        )
        await self._s.flush()

        access_token, ttl = create_access_token(
            user_id=user.id,
            school_id=user.school_id,
            token_version=user.token_version,
            session_id=session.id,
        )
        return RefreshResponse(access_token=access_token, refresh_token=new_refresh, expires_in=ttl)

    # ---- logout / revocation ----------------------------------------------

    async def logout(self, session_id: uuid.UUID) -> None:
        await self._repo.revoke_session(session_id)

    async def revoke_all_sessions(self, user_id: uuid.UUID) -> None:
        await self._repo.revoke_all_user_sessions(user_id)
        await self._repo.increment_token_version(user_id)

    # ---- profile ------------------------------------------------------------

    async def get_user(self, user_id: uuid.UUID) -> User | None:
        """The raw user row, or None. Public seam for other modules that need
        a user's existence/school without profile's grant loading (the access
        router uses this; reaching identity.repository directly is a forbidden
        cross-module edge — contracts.ini)."""
        return await self._repo.get_user_by_id(user_id)

    async def profile(self, user_id: uuid.UUID) -> UserProfileResponse:
        """The signed-in user with their effective permissions (Phase 6).

        The web client renders its navigation from effective_permissions —
        the UI hides actions it has no permission for; the backend still
        enforces everything independently (spec: UI hiding is UX, never the
        gate). Grants come through the access gateway (access.dependency),
        not access.repository — a forbidden edge (contracts.ini).
        """
        from app.access.dependency import load_grants

        user = await self._repo.get_user_by_id(user_id)
        if user is None:
            raise ProblemError(NOT_FOUND, "User not found", status=404)
        grants = await load_grants(self._s, user_id)
        return UserProfileResponse(
            user_id=user.id,
            school_id=user.school_id,
            email=str(user.email),
            username=str(user.username),
            is_super_admin=user.is_super_admin,
            roles=[],
            effective_permissions=[
                EffectivePermission(code=code, scope_type=scope) for code, scope in grants
            ],
        )

    # ---- users ------------------------------------------------------------

    async def create_user(
        self,
        *,
        school_id: uuid.UUID,
        email: str,
        username: str,
        password: str,
        full_name: str | None = None,
        staff_no: str | None = None,
        is_super_admin: bool = False,
    ) -> User:
        existing = await self._repo.get_user_by_email(school_id, email)
        if existing is not None:
            raise ProblemError(CONFLICT, "A user with this email already exists")
        if staff_no is not None:
            duplicate = await self._repo.get_user_by_staff_no(school_id, staff_no)
            if duplicate is not None:
                raise ProblemError(
                    CONFLICT, "Another staff member already has this staff number", status=409
                )
        user = User(
            id=uuid.uuid4(),
            school_id=school_id,
            email=email,
            username=username,
            full_name=full_name or None,
            staff_no=staff_no or None,
            password_hash=_password_context().hash(password),
            is_super_admin=is_super_admin,
        )
        return await self._repo.create_user(user)

    async def set_user_status(self, *, user_id: uuid.UUID, new_status: str) -> User:
        """Change a user's status (active/suspended/deactivated).

        Refuses to deactivate or demote the last active Super Admin (spec
        §7.1 D9) with a clean 409; the DB trigger is the hard backstop.
        Moving a user out of active revokes their sessions and bumps
        token_version so outstanding access tokens die within one cache TTL.
        """
        user = await self._repo.get_user_by_id(user_id)
        if user is None:
            raise ProblemError(NOT_FOUND, "User not found", status=404)

        if user.is_super_admin and user.status == "active" and new_status != "active":
            others = await self._repo.count_active_super_admins(
                user.school_id, exclude_user_id=user.id
            )
            if others == 0:
                raise ProblemError(
                    CONFLICT, "Cannot deactivate the last active Super Admin", status=409
                )

        user.status = new_status
        await self._repo.update_user(user)

        if user.status != "active":
            # A user who can no longer log in must not keep live sessions.
            await self._repo.revoke_all_user_sessions(user.id)
            await self._repo.increment_token_version(user.id)
        return user

    async def setup_mfa(self, user: User) -> MfaSetupResponse:

        secret = pyotp.random_base32()
        user.mfa_secret = secret
        await self._s.flush()
        uri = pyotp.totp.TOTP(secret).provisioning_uri(name=user.email, issuer_name="Markbook")
        return MfaSetupResponse(secret=secret, otpauth_uri=uri)

    async def verify_mfa(self, user: User, totp_code: str) -> bool:
        """Check a TOTP code; the FIRST successful verify completes enrolment
        (mfa_enabled flips here — until then the secret is pending and
        reauth still treats the account as non-MFA)."""

        if not user.mfa_secret:
            return False
        ok = pyotp.TOTP(user.mfa_secret).verify(totp_code, valid_window=1)
        if ok and not user.mfa_enabled:
            user.mfa_enabled = True
        return ok

    # ---- step-up re-auth (Phase 5, spec §7.1) -------------------------------

    async def reauth(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        password: str,
        totp_code: str | None = None,
    ) -> tuple[str, int]:
        """Fresh credential check for sensitive operations (lock/publish).

        Returns a NEW access token for the SAME session with a `reauth_at`
        claim — the caller's original token stays valid but does not satisfy
        the reauth window. `session_id` comes from the caller's verified JWT
        (the reauth endpoint is only reachable by an authenticated actor), so
        the step-up token cannot outlive the session it was minted for.
        Deliberately no lockout/throttling on failure: the caller is already
        an authenticated principal, and a stolen-token attacker gains nothing
        by seeing 401s. Wrong password is a plain 401.
        """
        user = await self._repo.get_user_by_id(user_id)
        if user is None or user.status != "active":
            raise ProblemError(ACCOUNT_NOT_ACTIVE, "Account is not active", status=403)

        if not _password_context().verify(password, user.password_hash):
            raise ProblemError(INVALID_CREDENTIALS, "Invalid password", status=401)

        if user.mfa_enabled:
            if not totp_code:
                raise ProblemError(
                    MFA_REQUIRED, "MFA code required to complete re-authentication", status=401
                )
            if not await self.verify_mfa(user, totp_code):
                raise ProblemError(INVALID_CREDENTIALS, "Invalid MFA code", status=401)

        token, ttl = create_access_token(
            user_id=user.id,
            school_id=user.school_id,
            token_version=user.token_version,
            session_id=session_id,
            reauth_at=int(datetime.now(UTC).timestamp()),
            reauth_mfa=user.mfa_enabled,  # TOTP verified above iff mfa_enabled
        )
        return token, ttl

    # ---- devices (Phase 7, spec §11.1) ---------------------------------------

    async def register_sync_device(
        self,
        *,
        user_id: uuid.UUID,
        school_id: uuid.UUID,
        label: str | None,
        platform: str | None,
    ) -> tuple[Device, str]:
        """A DELIBERATE sync device (distinct from login-session devices):
        registered by the user for offline work. A random per-device key is
        returned in this response and given to the user once — sync requests
        today authenticate with the JWT + `x-device-id` (active + owned); the
        key is not yet verified on the wire (retained for future offline
        re-authentication)."""
        device_key = secrets.token_bytes(32)
        device = Device(
            id=uuid.uuid4(),
            user_id=user_id,
            school_id=school_id,
            label=label,
            platform=platform,
            device_key=device_key,
        )
        await self._repo.create_device(device)
        return device, device_key.hex()

    async def get_active_device(
        self, *, user_id: uuid.UUID, school_id: uuid.UUID, device_id: uuid.UUID
    ) -> Device | None:
        """The §11.3 step-2 check: the device must exist, belong to the
        user, and not be revoked."""
        device = await self._repo.get_device_by_id(device_id)
        if (
            device is None
            or device.user_id != user_id
            or device.school_id != school_id
            or device.revoked_at is not None
        ):
            return None
        await self._repo.touch_device(device)
        return device

    async def list_devices(
        self,
        *,
        user_id: uuid.UUID | None,
        school_id: uuid.UUID,
        page_size: int = 50,
        cursor: Cursor | None = None,
        backward: bool = False,
    ) -> tuple[list[Device], int, int, str | None, str | None]:
        """A user's own registered devices, or — when user_id is None — every
        device in the school (the administrator's view)."""
        if user_id is None:
            return await self._repo.list_school_devices(
                school_id=school_id,
                page_size=page_size,
                cursor=cursor,
                backward=backward,
            )
        return await self._repo.list_devices(
            user_id=user_id,
            school_id=school_id,
            page_size=page_size,
            cursor=cursor,
            backward=backward,
        )

    async def approve_device(self, *, school_id: uuid.UUID, device_id: uuid.UUID) -> bool:
        """Approve a pending login device (round-1 D1, `devices.manage`). The
        approved browser may sign in from its next attempt."""
        device = await self._repo.get_device_by_id(device_id)
        if device is None or device.school_id != school_id:
            return False
        return await self._repo.approve_device(device_id)

    async def revoke_device(
        self,
        *,
        user_id: uuid.UUID,
        school_id: uuid.UUID,
        device_id: uuid.UUID,
        is_manager: bool = False,
    ) -> bool:
        """Revoke a device (spec §13.1 — revoke a compromised device). The
        device's local data is wiped by the CLIENT on its next contact.
        A `devices.manage` holder may revoke ANY school device; everyone else
        only their own."""
        device = await self._repo.get_device_by_id(device_id)
        if device is None or device.school_id != school_id:
            return False
        if device.user_id != user_id and not is_manager:
            return False
        if device.revoked_at is None:
            await self._repo.revoke_device(device.id)
        return True

    async def reregister_device(
        self,
        *,
        user_id: uuid.UUID,
        school_id: uuid.UUID,
        device_id: uuid.UUID,
        is_manager: bool = False,
    ) -> bool:
        """Re-register a revoked login device (owner ruling 2026-12-29).

        A revoked browser identity could never sign in again — the revoked row
        was returned forever, so the error copy "have an administrator register
        it again under Devices" was not actually possible. This makes it true:
        the device returns to `pending_approval` with its token hash cleared,
        so the same browser identity can be approved afresh and complete a new
        tokenized login. Only login-gated (`identity`-carrying) and revoked
        devices qualify; re-registering an active device is refused (False →
        404), mirroring revoke's scoping (managers may touch any school device,
        everyone else only their own)."""
        device = await self._repo.get_device_by_id(device_id)
        if device is None or device.school_id != school_id:
            return False
        if device.user_id != user_id and not is_manager:
            return False
        if device.revoked_at is None or device.identity is None:
            return False
        device.revoked_at = None
        device.pending_approval = True
        device.identity_token_hash = None
        return True
