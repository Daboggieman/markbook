"""System realm service — the universal system's business logic (Phase 8).

Tenant-free by design: the governing realm reads EVERY school's alerts, so
`system_alerts` carries NO RLS (migration 0016) and no tenant context is
needed to cross schools here. The tenant tables the registry touches
(`devices`, `users`) DO have RLS — the routers that call the per-school
methods (`school_footing`, `approve_first_device`) set that school's tenant
context for the transaction. `schools` itself is the tenant root and has no
RLS, so the registry list refuses no context.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.platform.models import School
from app.platform.pagination import Cursor, page_window
from app.system import models as sys_models
from app.system import schemas


class SystemService:
    """One instance per request/transaction — owns no connection of its own."""

    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # --- alerts -------------------------------------------------------------

    async def list_alerts(
        self,
        *,
        page_size: int = 50,
        cursor: Cursor | None = None,
        backward: bool = False,
    ) -> tuple[list[schemas.SystemAlertItem], int, int, str | None, str | None]:
        """Newest-first keyset page over EVERY school's alerts (system-wide)."""
        stmt = select(sys_models.SystemAlert)
        rows, total, returned, next_cursor, prev_cursor = await page_window(
            self._s,
            stmt,
            sort_col=sys_models.SystemAlert.at,
            pk_col=sys_models.SystemAlert.id,
            sort_value_of=lambda e: e.at.isoformat(),
            sort_value_cast=lambda s: datetime.fromisoformat(s),
            page_size=page_size,
            cursor=cursor,
            backward=backward,
            descending=True,
        )
        items = [
            schemas.SystemAlertItem(
                id=e.id,
                school_id=e.school_id,
                at=e.at,
                severity=e.severity,
                code=e.code,
                details=e.details,
                seen=e.seen,
            )
            for e in rows
        ]
        return items, total, returned, next_cursor, prev_cursor

    async def record_alert(
        self,
        *,
        school_id: uuid.UUID | None = None,
        severity: str = "info",
        code: str,
        details: dict[str, Any] | None = None,
    ) -> sys_models.SystemAlert:
        """Append one alert to the system box; the caller owns the commit."""
        alert = sys_models.SystemAlert(
            school_id=school_id,
            severity=severity,
            code=code,
            details=details,
        )
        self._s.add(alert)
        return alert

    # --- registry -----------------------------------------------------------

    async def list_schools(self) -> list[schemas.SchoolRegistryItem]:
        """Every registered school, oldest first. `schools` is the tenant root
        (no RLS), so this needs no tenant context to see the whole registry."""
        result = await self._s.execute(
            select(School).order_by(School.created_at.asc(), School.id.asc())
        )
        return [
            schemas.SchoolRegistryItem(
                id=s.id,
                name=s.name,
                created_at=s.created_at,
                device_count=0,
                active_user_count=0,
            )
            for s in result.scalars()
        ]

    async def school_footing(self, school_id: uuid.UUID) -> dict[str, int]:
        """A registered school's footprint (devices, active users).

        RLS-correct: `devices` and `users` are tenant tables, so the caller
        must have set this school's tenant context on the transaction (the
        router does) BEFORE counting.
        """
        from app.identity.models import Device, User

        devices = await self._s.scalar(
            select(func.count()).select_from(Device).where(Device.school_id == school_id)
        )
        users = await self._s.scalar(
            select(func.count())
            .select_from(User)
            .where(User.school_id == school_id, User.status == "active")
        )
        return {"device_count": int(devices or 0), "active_user_count": int(users or 0)}

    async def create_school(self, *, name: str) -> School:
        """Register a new school into the universal registry (operator's job).

        The launch comment on the model ("exactly one row seeded at launch")
        is a bootstrap fact, not a constraint — this is the mechanism the
        universal system uses to bring more schools online.
        """
        school = School(name=name)
        self._s.add(school)
        return school

    # --- first-device approval ----------------------------------------------

    async def approve_first_device(
        self, *, school_id: uuid.UUID, device_id: uuid.UUID
    ) -> bool:
        """Owner approves a school's FIRST login device (bootstrap gate).

        Before the school has any local device manager, its bootstrap browser
        sits `pending_approval`; the universal operator approves it here. The
        caller must run under that school's tenant context (RLS on `devices`).
        Refuses (False → 404) a device that is not that school's pending one.
        """
        from app.identity.models import Device

        device = await self._s.get(Device, device_id)
        if device is None or device.school_id != school_id:
            return False
        if not device.pending_approval:
            return False
        device.pending_approval = False
        return True
