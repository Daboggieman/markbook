"""Place the E2E runner's device on the Seed School (runbook helper).

Round-1 D1 device-gated login means a browser may only sign in from a
registered device, and a fresh school auto-registers only its FIRST device.
The E2E walk (apps/web/e2e) signs in as the single device `e2e-runner`; on a
fresh DB that device bootstraps and mints its token at the walk's first
login, but on a KEPT dev DB the Seed School already holds an active device
(the owner's own dev browser), so any new device — the E2E runner included —
lands PENDING and must be approved before it can sign in.

This helper grants that approval ahead of the run: it places `e2e-runner` in
the same state an administrator's approval + first tokenized login leaves it
in — active (not pending, not revoked) with NO token hash yet, so the walk's
first login still mints and persists the server-issued token over the real
HTTP path. Idempotent: running it on a fresh DB (where the walk bootstraps)
or after the device is already active is a no-op.

Usage (from apps/api; .venv lives there):
    Linux/macOS:  .venv/bin/python scripts/seed_e2e_device.py
    Windows:      .venv\\Scripts\\python.exe scripts/seed_e2e_device.py

Uses the app role (MARKBOOK_DATABASE_URL) with tenant context set — the same
write path the API itself uses. Run it after `seed_dev_admin.py` and before
`npm run e2e` on a non-fresh DB.
"""

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from app.identity.models import Device  # noqa: E402
from app.identity.repository import IdentityRepository  # noqa: E402
from app.platform.db import (  # noqa: E402
    get_engine,
    get_sessionmaker,
    set_tenant_context,
)

SCHOOL_ID = "00000000-0000-7000-8000-000000000001"  # 'Seed School' from 0001
E2E_DEVICE_ID = "e2e-runner"
ADMIN_EMAIL = "admin@seed.school"


async def main() -> int:
    engine = get_engine()
    maker = get_sessionmaker()
    async with maker() as session:
        await set_tenant_context(session, SCHOOL_ID)
        repo = IdentityRepository(session)

        existing = await repo.get_device_by_identity(uuid.UUID(SCHOOL_ID), E2E_DEVICE_ID)
        if existing is not None:
            if not existing.pending_approval:
                print("e2e-runner device already active — nothing to do")
                await engine.dispose()
                return 0
            # Pending (created by a rejected login): approve it — the state a
            # Devices-screen approval leaves it in, awaiting its first
            # tokenized login (which the walk performs over HTTP).
            await repo.approve_device(existing.id)
        else:
            # Not present at all: create it approved-and-tokenless — the same
            # state the fresh-school bootstrap ends in, so the walk's first
            # login mints the token over HTTP rather than bootstrapping.
            admin = await repo.get_user_by_email(uuid.UUID(SCHOOL_ID), ADMIN_EMAIL)
            if admin is None:
                print("admin@seed.school not found — run seed_dev_admin.py first")
                await engine.dispose()
                return 1
            await repo.create_device(
                Device(
                    school_id=uuid.UUID(SCHOOL_ID),
                    user_id=admin.id,
                    identity=E2E_DEVICE_ID,
                )
            )
        await session.commit()
        print("e2e-runner device active on the Seed School")
    await engine.dispose()
    return 0


if __name__ == "__main__":
    if sys.platform == "win32":
        # psycopg async cannot run on the default ProactorEventLoop.
        raise SystemExit(asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop))
    raise SystemExit(asyncio.run(main()))
