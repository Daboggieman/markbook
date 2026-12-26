"""Identity repository — SQL queries (Phase 1)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.identity.models import Device, Session, User
from app.platform.pagination import Cursor, page_window


class IdentityRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # ---- users ------------------------------------------------------------

    async def get_user_by_email(self, school_id: UUID, email: str) -> User | None:
        result = await self._s.execute(
            select(User).where(User.school_id == school_id, User.email == email)
        )
        return result.scalar_one_or_none()

    async def get_user_by_staff_no(self, school_id: UUID, staff_no: str) -> User | None:
        """Another user in the school holding the same staff number, if any."""
        result = await self._s.execute(
            select(User).where(User.school_id == school_id, User.staff_no == staff_no)
        )
        return result.scalar_one_or_none()

    async def get_user_by_id(self, user_id: UUID) -> User | None:
        result = await self._s.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def create_user(self, user: User) -> User:
        self._s.add(user)
        await self._s.flush()
        return user

    async def update_user(self, user: User) -> User:
        self._s.add(user)
        await self._s.flush()
        return user

    async def count_active_super_admins(self, school_id: UUID, exclude_user_id: UUID) -> int:
        """Active super admins in the school other than `exclude_user_id`."""
        result = await self._s.execute(
            select(User).where(
                User.school_id == school_id,
                User.is_super_admin.is_(True),
                User.status == "active",
                User.id != exclude_user_id,
            )
        )
        return len(result.scalars().all())

    async def increment_token_version(self, user_id: UUID) -> None:
        await self._s.execute(
            update(User).where(User.id == user_id).values(token_version=User.token_version + 1)
        )

    async def record_failed_login(self, user_id: UUID) -> None:
        await self._s.execute(
            update(User)
            .where(User.id == user_id)
            .values(failed_login_count=User.failed_login_count + 1)
        )

    async def reset_failed_logins(self, user_id: UUID) -> None:
        await self._s.execute(
            update(User).where(User.id == user_id).values(failed_login_count=0, locked_until=None)
        )

    async def lock_user(self, user_id: UUID, locked_until) -> None:
        await self._s.execute(
            update(User).where(User.id == user_id).values(locked_until=locked_until)
        )

    # ---- sessions ---------------------------------------------------------

    async def create_session(self, session: Session) -> Session:
        self._s.add(session)
        await self._s.flush()
        return session

    async def get_session_by_refresh_hash(self, refresh_token_hash: bytes) -> Session | None:
        # FOR UPDATE serialises concurrent refreshes: two requests racing on
        # the SAME (still-valid) token would otherwise both read the original
        # hash, both rotate, and both return 200 — the client then stores one
        # token while the row holds the other, and the next refresh reads as
        # reuse and revokes the family. Locked: exactly one rotation commits;
        # the loser re-reads the committed row, misses the (rotated) current
        # hash, and falls through to the prev-hash probe in the service, where
        # it resolves as reuse → family revoked (the spec'd replay contract,
        # 07-security-notes.md: "treat any reuse-detected response as 'log in
        # again from scratch'"). The lock is what makes that resolution
        # deterministic rather than a stale-read double-rotation.
        result = await self._s.execute(
            select(Session)
            .where(Session.refresh_token_hash == refresh_token_hash)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def get_session_by_prev_refresh_hash(
        self, prev_refresh_token_hash: bytes
    ) -> Session | None:
        """Find a session whose immediately-rotated-away hash is `prev`.
        A hit means the presented token was already rotated — reuse (§7.1:
        the whole session family is revoked, not just the token)."""
        result = await self._s.execute(
            select(Session)
            .where(Session.previous_refresh_token_hash == prev_refresh_token_hash)
            .with_for_update()
        )
        return result.scalar_one_or_none()

    async def revoke_session(self, session_id: UUID) -> None:
        from datetime import UTC, datetime

        await self._s.execute(
            update(Session).where(Session.id == session_id).values(revoked_at=datetime.now(UTC))
        )

    async def revoke_all_user_sessions(self, user_id: UUID) -> None:
        from datetime import UTC, datetime

        await self._s.execute(
            update(Session)
            .where(Session.user_id == user_id, Session.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )

    # ---- devices ----------------------------------------------------------

    async def create_device(self, device: Device) -> Device:
        self._s.add(device)
        await self._s.flush()
        return device

    async def get_device_by_id(self, device_id: UUID) -> Device | None:
        result = await self._s.execute(select(Device).where(Device.id == device_id))
        return result.scalar_one_or_none()

    async def update_device_last_seen(self, device_id: UUID) -> None:
        from datetime import UTC, datetime

        await self._s.execute(
            update(Device).where(Device.id == device_id).values(last_seen_at=datetime.now(UTC))
        )

    async def revoke_device(self, device_id: UUID) -> None:
        from datetime import UTC, datetime

        await self._s.execute(
            update(Device).where(Device.id == device_id).values(revoked_at=datetime.now(UTC))
        )

    async def touch_device(self, device: Device) -> None:
        from datetime import UTC, datetime

        device.last_seen_at = datetime.now(UTC)
        await self._s.flush()

    async def store_identity_token_hash(self, device: Device, token_hash: bytes) -> None:
        """Persist a fresh device-token hash (round-1 D1 follow-up). The raw
        token is returned to the client once, at mint; only this hash is stored."""
        device.identity_token_hash = token_hash
        await self._s.flush()

    # ---- login-gate devices (round-1 D1) ---------------------------------

    async def any_active_device(self, school_id: UUID) -> bool:
        """True when the school has at least one non-revoked device. Drives
        the first-login bootstrap: a school with NO active devices lets its
        first login register its browser; once any device exists, unknown
        browsers are rejected until approved."""
        result = await self._s.execute(
            select(Device.id)
            .where(Device.school_id == school_id, Device.revoked_at.is_(None))
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def get_device_by_identity(self, school_id: UUID, identity: str) -> Device | None:
        result = await self._s.execute(
            select(Device).where(Device.school_id == school_id, Device.identity == identity)
        )
        return result.scalar_one_or_none()

    async def device_pending_count(self, school_id: UUID) -> int:
        result = await self._s.execute(
            select(Device.id).where(
                Device.school_id == school_id,
                Device.pending_approval.is_(True),
                Device.revoked_at.is_(None),
            )
        )
        return len(result.all())

    async def create_pending_device(
        self, school_id: UUID, user_id: UUID, identity: str
    ) -> Device:
        """Record a rejected login's browser so an administrator can approve
        it (round-1 D1). Re-attempting from the same identity is idempotent."""
        existing = await self.get_device_by_identity(school_id, identity)
        if existing is not None:
            return existing
        device = Device(
            school_id=school_id, user_id=user_id, identity=identity, pending_approval=True
        )
        self._s.add(device)
        await self._s.flush()
        return device

    async def approve_device(self, device_id: UUID) -> bool:
        """Flip a pending device to approved. Returns False when there is
        nothing to approve (already approved or revoked)."""
        result = await self._s.execute(
            select(Device).where(
                Device.id == device_id,
                Device.revoked_at.is_(None),
            )
        )
        device = result.scalar_one_or_none()
        if device is None or not device.pending_approval:
            return False
        device.pending_approval = False
        await self._s.flush()
        return True

    async def list_school_devices(
        self,
        *,
        school_id: UUID,
        page_size: int = 50,
        cursor: Cursor | None = None,
        backward: bool = False,
    ) -> tuple[list[Device], int, int, str | None, str | None]:
        """Every device in the school (all users), oldest first — the
        administrator's view behind the Devices screen."""
        stmt = (
            select(Device)
            .where(Device.school_id == school_id)
            .order_by(Device.registered_at, Device.id)
        )
        return await page_window(
            self._s,
            stmt,
            sort_col=Device.registered_at,
            pk_col=Device.id,
            sort_value_of=lambda d: d.registered_at.isoformat(),
            sort_value_cast=lambda s: datetime.fromisoformat(s),
            page_size=page_size,
            cursor=cursor,
            backward=backward,
        )

    async def list_devices(
        self,
        *,
        user_id: UUID,
        school_id: UUID,
        page_size: int = 50,
        cursor: Cursor | None = None,
        backward: bool = False,
    ) -> tuple[list[Device], int, int, str | None, str | None]:
        """The user's registered devices, oldest first, keyset-paginated."""
        stmt = (
            select(Device)
            .where(Device.user_id == user_id, Device.school_id == school_id)
            .order_by(Device.registered_at, Device.id)
        )
        return await page_window(
            self._s,
            stmt,
            sort_col=Device.registered_at,
            pk_col=Device.id,
            sort_value_of=lambda d: d.registered_at.isoformat(),
            sort_value_cast=lambda s: datetime.fromisoformat(s),
            page_size=page_size,
            cursor=cursor,
            backward=backward,
        )
