"""Identity router â€” HTTP layer only (Phase 1).

Every route declares `require(...)` or `@public` (route-coverage guard).
Business logic lives in `identity.service`; this module never touches
repositories directly.
"""
# ruff: noqa: B008  â€” Depends(require(...)) in defaults is the FastAPI idiom.

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from app.access.dependency import authenticated, get_actor_db, load_grants, public, require
from app.access.schemas import UserProfileResponse
from app.access.service import Actor
from app.identity import schemas
from app.identity.service import IdentityService
from app.platform.db import tenant_session
from app.platform.errors import ProblemError
from app.platform.idempotency import require_idempotency_key
from app.platform.pagination import Page

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    if request.client:
        return request.client.host
    return None


# ---------------------------------------------------------------------------
# Auth endpoints
# ---------------------------------------------------------------------------


@public
@router.post("/login", response_model=schemas.LoginResponse)
async def login(
    request: Request,
    body: schemas.LoginRequest,
) -> schemas.LoginResponse:
    """Password login. Throttled per (email, IP) and per IP (spec Â§7.1)."""
    ip = _client_ip(request)
    # Seed School is the single tenant at launch (spec Â§5).
    school_id = UUID("00000000-0000-7000-8000-000000000001")
    async with tenant_session(str(school_id)) as session:
        service = IdentityService(session)
        response, _session = await service.login(
            school_id=school_id,
            email=body.email,
            password=body.password,
            ip=ip,
            user_agent=request.headers.get("User-Agent"),
            device_label=body.device_label,
            device_platform=body.device_platform,
            device_id=body.device_id,
            device_token=body.device_token,
        )
        return response


@public
@router.post("/refresh", response_model=schemas.RefreshResponse)
async def refresh(body: schemas.RefreshRequest) -> schemas.RefreshResponse:
    """Rotate the refresh token; reuse revokes the whole session family."""
    from app.platform.db import get_sessionmaker

    maker = get_sessionmaker()
    async with maker() as session:
        service = IdentityService(session)
        response = await service.refresh(body.refresh_token, ip=None)
        await session.commit()
        return response


@router.post("/logout")
async def logout(
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> dict[str, str]:
    """Revoke the current session (spec Â§7.1).

    Self-service: any signed-in principal may end their OWN session — a
    permission gate here (e.g. sessions.manage) would 403 every ordinary
    user's sign-out button.
    """
    from app.identity.repository import IdentityRepository

    repo = IdentityRepository(session)
    await repo.revoke_session(actor.session_id)
    await session.commit()
    return {"status": "logged_out"}


@router.post("/reauth", response_model=schemas.ReauthResponse)
async def reauth(
    body: schemas.ReauthRequest,
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> schemas.ReauthResponse:
    """Step-up credential check (spec 7.1).

    Verifies the password (and the TOTP code when the user has MFA enabled)
    and returns a NEW access token for the SAME session carrying a
    `reauth_at` claim. Sensitive routes (lock, publish) require that claim
    to be within the last 5 minutes; publish additionally requires the MFA
    flag on the claim. The caller's original token remains valid but never
    satisfies those routes.
    """
    service = IdentityService(session)
    token, ttl = await service.reauth(
        user_id=actor.user_id,
        session_id=actor.session_id,
        password=body.password,
        totp_code=body.totp_code,
    )
    return schemas.ReauthResponse(access_token=token, expires_in=ttl)


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


@router.get("/users/me", response_model=UserProfileResponse)
async def users_me(
    actor: Actor = Depends(authenticated()),
    session=Depends(get_actor_db),
) -> UserProfileResponse:
    """The signed-in user with their effective permissions (Phase 6).

    The web client renders its navigation from effective_permissions — the
    UI hides actions the actor lacks, while the backend enforces every
    action independently. Viewing your own profile needs no permission,
    hence `authenticated()` rather than `require(...)`.
    """
    service = IdentityService(session)
    return await service.profile(actor.user_id)


# ---------------------------------------------------------------------------
# MFA
# ---------------------------------------------------------------------------


@router.get("/users/me/mfa/setup", response_model=schemas.MfaSetupResponse)
async def mfa_setup(
    actor: Actor = Depends(require("users.edit")),
    session=Depends(get_actor_db),
) -> schemas.MfaSetupResponse:
    """Generate a new TOTP secret for the current user."""
    from app.identity.repository import IdentityRepository

    repo = IdentityRepository(session)
    user = await repo.get_user_by_id(actor.user_id)
    if user is None:
        raise ProblemError("NOT_FOUND", "User not found", status=404)
    service = IdentityService(session)
    return await service.setup_mfa(user)


@router.post("/users/me/mfa/verify")
async def mfa_verify(
    body: schemas.MfaVerifyRequest,
    actor: Actor = Depends(require("users.edit")),
    session=Depends(get_actor_db),
) -> dict[str, bool]:
    """Verify a TOTP code."""
    from app.identity.repository import IdentityRepository

    repo = IdentityRepository(session)
    user = await repo.get_user_by_id(actor.user_id)
    if user is None:
        raise ProblemError("NOT_FOUND", "User not found", status=404)
    service = IdentityService(session)
    ok = await service.verify_mfa(user, body.totp_code)
    if ok:
        # the enrolment flip must persist — without this the account never
        # becomes MFA-enabled and publish's reauth_mfa gate never opens
        await session.commit()
    return {"verified": ok}


# ---------------------------------------------------------------------------
# Users (admin)
# ---------------------------------------------------------------------------


@router.get(
    "/users",
    response_model=Page[schemas.UserListItem],
    dependencies=[Depends(require("users.view"))],
)
async def list_users(
    actor: Actor = Depends(require("users.view")),
    session=Depends(get_actor_db),
    q: str | None = Query(default=None, max_length=100),
    class_id: UUID | None = Query(default=None),
    page_size: int | None = Query(default=None, ge=1, le=200),
    cursor: str | None = Query(default=None),
    before: str | None = Query(default=None),
) -> Page[schemas.UserListItem]:
    """List staff scoped to the actor's school (RLS enforced), searchable by
    name / email / username / staff number and filterable by class
    (a teaching assignment to that class). Paginated (spec §2.3)."""
    from sqlalchemy import func, select

    from app.academic.models import TeacherAssignment
    from app.identity.models import User
    from app.platform.pagination import page_window, parse_cursor_pair, validate_page_size

    stmt = select(User).where(User.school_id == actor.school_id)
    if q:
        needle = f"%{q.lower()}%"
        stmt = stmt.where(
            func.lower(User.email).like(needle)
            | func.lower(User.username).like(needle)
            | func.lower(User.full_name).like(needle)
            | func.lower(User.staff_no).like(needle)
        )
    if class_id is not None:
        stmt = stmt.where(
            select(TeacherAssignment.id)
            .where(
                TeacherAssignment.teacher_user_id == User.id,
                TeacherAssignment.school_id == actor.school_id,
                TeacherAssignment.class_id == class_id,
            )
            .exists()
        )
    walk_cursor, backward = parse_cursor_pair(cursor, before)
    rows, total, returned, next_cursor, prev_cursor = await page_window(
        session,
        stmt,
        sort_col=User.email,
        pk_col=User.id,
        sort_value_of=lambda u: u.email,
        page_size=validate_page_size(page_size),
        cursor=walk_cursor,
        backward=backward,
    )
    return Page[schemas.UserListItem](
        items=[schemas.UserListItem.model_validate(u) for u in rows],
        total=total,
        page_size=returned,
        next_cursor=next_cursor,
        prev_cursor=prev_cursor,
    )


@router.post(
    "/users",
    response_model=schemas.UserResponse,
    status_code=201,
    dependencies=[Depends(require("users.create"))],
)
async def create_user(
    body: schemas.UserCreate,
    _key: str = Depends(require_idempotency_key),
    actor: Actor = Depends(require("users.create")),
    session=Depends(get_actor_db),
) -> schemas.UserResponse:
    """Create a user. Creating a Super Admin requires roles.manage (the
    flag is not granted by users.create — the promise made here is enforced
    below, not just documented)."""
    if body.is_super_admin:
        from app.access.service import authorize

        grants = await load_grants(session, actor.user_id)
        authorize(grants, "roles.manage")
    service = IdentityService(session)
    user = await service.create_user(
        school_id=actor.school_id,
        email=body.email,
        username=body.username,
        password=body.password,
        full_name=body.full_name,
        staff_no=body.staff_no,
        is_super_admin=body.is_super_admin,
    )
    return schemas.UserResponse.model_validate(user)


@router.patch(
    "/users/{user_id}",
    response_model=schemas.UserResponse,
    dependencies=[Depends(require("users.edit"))],
)
async def change_user_status(
    user_id: UUID,
    body: schemas.UserStatusUpdate,
    actor: Actor = Depends(require("users.edit")),
    session=Depends(get_actor_db),
) -> schemas.UserResponse:
    """Change a user's status (active/suspended/deactivated).

    Deactivating the last active Super Admin returns 409 (spec Â§7.1 D9).
    """
    service = IdentityService(session)
    user = await service.set_user_status(user_id=user_id, new_status=body.status)
    await session.commit()
    return schemas.UserResponse.model_validate(user)
