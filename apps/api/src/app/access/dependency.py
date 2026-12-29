"""FastAPI authorization dependencies (Phase 1).

`require(permission, resource_loader)` is mandatory on every route. A CI test
(route-coverage guard) fails if any route lacks `require` or an explicit
`@public` marker.

The actor is derived from the JWT only — school_id never comes from client
input (spec §5). `token_version` is checked through a short Redis cache
(30 s TTL) to avoid a DB hit on every request; a revocation bumps the cache
version so tokens expire within one TTL window.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.access.repository import AccessRepository
from app.access.service import (
    SENSITIVE_PERMISSIONS,
    Actor,
    ResourceRef,
    authorize,
    scope_filter,
)
from app.platform.config import get_settings
from app.platform.db import get_sessionmaker, set_tenant_context
from app.platform.errors import PERMISSION_DENIED, ProblemError
from app.platform.logging import get_logger
from app.platform.throttling import check_user_rate_limit

log = get_logger("auth")

TOKEN_VERSION_CACHE_TTL = 30  # seconds (spec §7.1)
_PUBLIC_ATTR = "_markbook_public"


def public(func: Any) -> Any:
    """Mark a route as public so the route-coverage test skips it."""
    setattr(func, _PUBLIC_ATTR, True)
    return func


def decode_bearer(request: Request) -> dict[str, Any]:
    """Extract and decode the JWT from the Authorization header.

    Raises ProblemError(401) if absent or malformed.
    """
    from app.identity.tokens import decode_access_token

    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise ProblemError(
            PERMISSION_DENIED,
            "Missing bearer token",
            status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = auth.removeprefix("Bearer ").strip()
    try:
        return decode_access_token(token)
    except Exception as exc:
        raise ProblemError(
            PERMISSION_DENIED, "Invalid or expired access token", status=401
        ) from exc


async def get_cached_token_version(user_id: UUID) -> int | None:
    """Return the current token_version from Redis, or None if not cached.

    On cache miss, load from DB and populate the cache. Returns None if the
    user has never had a session (first login has version=1, which == default).
    """
    from app.platform.redis_cache import get_cached_token_version as _cached

    return await _cached(user_id)


async def load_grants(session: Any, user_id: UUID) -> list[tuple[str, str]]:
    """Load effective (permission_code, scope_type) pairs from the DB.

    The sanctioned gateway for other modules that need the actor's grants
    (e.g. identity's /users/me profile): modules may not import
    access.repository, but the access-owned grants query is exactly what
    this edge exists for (contracts.ini gateway note, 2026-10-26).
    """
    repo = AccessRepository(session)
    return await repo.effective_permissions(user_id)


async def _load_grants(session: Any, user_id: UUID) -> list[tuple[str, str]]:
    """Back-compat alias — internal callers."""
    return await load_grants(session, user_id)


def require(
    permission: str,
    resource_loader: Callable[..., Any] | None = None,
) -> Callable[[Request], Awaitable[Actor]]:
    """Route dependency: authenticate, then authorize `permission`.

    Usage::

        @router.get("/students")
        async def list_students(
            actor: Actor = Depends(require("students.view")),
            session: AsyncSession = Depends(get_db_session),
        ): ...

    With a resource::

        @router.patch("/students/{student_id}")
        async def edit_student(
            student_id: UUID,
            actor: Actor = Depends(
                require(
                    "students.edit",
                    lambda session, path_params: load_student(session, student_id),
                )
            ),
        ): ...

    `resource_loader(session, path_params)` is called only when the permission
    is `assigned` or `own`; it must return a `ResourceRef` or None.
    """

    async def dependency(request: Request) -> Actor:
        actor = await _authenticate(request)

        # The smaller SENSITIVE budget on top of the global default (Phase 8):
        # `_authenticate` already counted this request against the default
        # bucket, so only a sensitive permission stacks a second, smaller
        # budget here — a non-sensitive route must NOT draw the default bucket
        # twice (that would silently halve the configured user_rate_limit).
        if permission in SENSITIVE_PERMISSIONS:
            await check_user_rate_limit(
                user_id=str(actor.user_id),
                sensitive=True,
            )

        maker = get_sessionmaker()
        async with maker() as session:
            async with session.begin():
                await set_tenant_context(session, str(actor.school_id))
                grants = await _load_grants(session, actor.user_id)
                resource: ResourceRef | None = None
                if resource_loader is not None:
                    resource = resource_loader(session, request.path_params)

                try:
                    authorize(grants, permission, resource, actor=actor)
                except ProblemError:
                    if permission in SENSITIVE_PERMISSIONS:
                        log.warning(
                            "permission_denied",
                            permission=permission,
                            user_id=str(actor.user_id),
                            path=str(request.url.path),
                        )
                    raise

        return actor

    return dependency


async def _authenticate(request: Request) -> Actor:
    """Decode the bearer token and verify token_version against Redis."""
    claims = decode_bearer(request)
    version_now = await get_cached_token_version(UUID(claims["sub"]))
    if version_now is not None and int(claims["token_version"]) != version_now:
        raise ProblemError(
            PERMISSION_DENIED,
            "Token revoked; sign in again",
            status=401,
            headers={"WWW-Authenticate": "Bearer"},
        )
    # The GLOBAL per-user default budget (Phase 8, §13.1) — checked here so it
    # covers every authenticated route, `require` and self-service alike.
    # `require` adds the smaller sensitive budget on top (below).
    await check_user_rate_limit(user_id=str(claims["sub"]), sensitive=False)
    return Actor(
        user_id=UUID(claims["sub"]),
        school_id=UUID(claims["school_id"]),
        token_version=int(claims["token_version"]),
        session_id=UUID(claims["session_id"]),
    )


def require_any(
    *permissions: str,
) -> Callable[[Request], Awaitable[Actor]]:
    """As require(), but grants ANY of the permissions (OR semantics).

    Used where the same action used to demand one coarse code and a finer
    code is now also intended to allow it — e.g. creating an enrolment used
    to be `academic.manage` only; a Registrar holding the dedicated
    `enrolments.create` should pass without the academic-management bundle.
    The check is scope-agnostic (these are school-scope codes); a caller that
    needs resource-level scoping should use `require` per permission instead.
    """

    async def dependency(request: Request) -> Actor:
        actor = await _authenticate(request)
        maker = get_sessionmaker()
        async with maker() as session:
            async with session.begin():
                await set_tenant_context(session, str(actor.school_id))
                grants = await _load_grants(session, actor.user_id)
        codes = {code for code, _scope in grants}
        granted = [p for p in permissions if p in codes]
        if not granted:
            raise ProblemError(
                PERMISSION_DENIED,
                f"Missing one of: {', '.join(permissions)}",
                status=403,
            )
        return actor

    return dependency


def require_system_admin() -> Callable[[Request], Awaitable[Actor]]:
    """Universal-system gate (Phase 8): the bearer must be `is_super_admin`.

    The governing realm is tenant-free — its tables (migration 0016) carry no
    RLS — so authorization lives at the APPLICATION layer, never the DB. The
    flag is read from the users row rather than trusted from JWT claims, so a
    downgrade takes effect immediately. The operator's own school owns the
    row and is used only to satisfy the RLS on `users` while the flag is read;
    the actor's school_id never limits what the realm may read afterwards.
    """

    async def dependency(request: Request) -> Actor:
        from app.identity.models import User

        actor = await _authenticate(request)
        maker = get_sessionmaker()
        async with maker() as session:
            async with session.begin():
                await set_tenant_context(session, str(actor.school_id))
                user = await session.get(User, actor.user_id)
                authorized = bool(user is not None and user.is_super_admin)
        if not authorized:
            raise ProblemError(
                PERMISSION_DENIED,
                "System administrator role required",
                status=403,
            )
        return actor

    return dependency


def require_with_scope(
    permission: str,
) -> Callable[[Request], Awaitable[tuple[Actor, str]]]:
    """As require(), but returns `(actor, scope)` for list endpoints.

    Lists have no single resource to authorize against — the scoping IS the
    authorization (spec §7.2). The caller passes the returned scope to the
    service: 'school' lists everything, 'assigned' narrows to the actor's
    teacher assignments (Phase 2 resolver), 'own' the service's call.
    """

    async def dependency(request: Request) -> tuple[Actor, str]:
        actor = await _authenticate(request)
        maker = get_sessionmaker()
        async with maker() as session:
            async with session.begin():
                await set_tenant_context(session, str(actor.school_id))
                grants = await _load_grants(session, actor.user_id)
        scope = scope_filter(grants, permission)
        return actor, scope

    return dependency


def authenticated() -> Callable[[Request], Awaitable[Actor]]:
    """Authenticate only — no permission. For self-service routes whose
    whole point is re-proving identity (POST /auth/reauth): requiring a
    permission there would exclude exactly the users who need the endpoint.
    Satisfies the route-coverage guard (a real authentication dependency)."""

    async def dependency(request: Request) -> Actor:
        return await _authenticate(request)

    return dependency


def require_reauth(*, require_mfa: bool = False) -> Callable[[Request], Awaitable[Actor]]:
    """Step-up gate for sensitive routes (spec §7.1/§10): the bearer token
    must carry a `reauth_at` claim minted by POST /auth/reauth within the
    last REAUTH_WINDOW_SECONDS (5 min default).

    `require_mfa=True` (publish) additionally requires that the reauth was
    completed WITH a TOTP code — the claim is only set when the user's MFA
    was verified, so a user without MFA enrolled can never satisfy it
    (MFA is mandatory for roles holding results.publish, spec §7.1).

    A normal login token has no `reauth_at` claim and never satisfies the
    window — the claim cannot be forged without the JWT secret, and it is
    bounded by the access token's own expiry.
    """
    from datetime import UTC, datetime

    from app.platform.errors import MFA_REQUIRED, REAUTH_REQUIRED

    async def dependency(request: Request) -> Actor:
        actor = await _authenticate(request)
        claims = decode_bearer(request)
        reauth_at = claims.get("reauth_at")
        if not reauth_at:
            raise ProblemError(
                REAUTH_REQUIRED,
                "This action requires recent re-authentication; call POST /auth/reauth",
                status=401,
            )
        window = get_settings().reauth_window_seconds
        if int(reauth_at) < int(datetime.now(UTC).timestamp()) - window:
            raise ProblemError(
                REAUTH_REQUIRED,
                "Re-authentication has expired; call POST /auth/reauth again",
                status=401,
            )
        if require_mfa and not claims.get("reauth_mfa"):
            raise ProblemError(
                MFA_REQUIRED,
                "Publishing requires MFA; re-authenticate with your TOTP code",
                status=401,
            )
        return actor

    return dependency


async def get_actor_db(request: Request) -> AsyncIterator[AsyncSession]:
    """DB dependency with the tenant context derived from the bearer token.

    get_db leaves `app.school_id` unset, and RLS then hides every row from the
    non-superuser app role — any route reading tenant data must use this one.
    """
    claims = decode_bearer(request)
    school_id = str(UUID(claims["school_id"]))
    async with get_sessionmaker()() as session:
        async with session.begin():
            await set_tenant_context(session, school_id)
            yield session


def get_db_session(school_id: str = "-") -> Any:
    """Placeholder — replaced by platform.db.get_db in the real app factory.

    Phase 1 router wiring will use the real get_db.
    """
    from app.platform.db import get_db

    return Depends(get_db)
