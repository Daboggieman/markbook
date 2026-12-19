"""Login throttling — Redis-backed counters (spec §7.1).

Counters live per (email, IP) and per IP. Each failure increments a counter;
a success resets both. The counter's TTL is set on the FIRST failure and is
FIXED thereafter (the lockout window measured from the first failure) — it
does not lengthen with each subsequent failure. A lockout attempt is
rejected up front by `check_login_throttle` (before any increment), so the
counter cannot be armed higher by hammering the locked account; it simply
expires after `window` seconds. The module reuses the platform Redis client
from idempotency so there is exactly one connection pool per process.
"""

from time import time

from app.platform.config import get_settings
from app.platform.errors import RATE_LIMITED, ProblemError
from app.platform.idempotency import get_redis

_EMAIL_PREFIX = "throttle:login:email"
_IP_PREFIX = "throttle:login:ip"


def _email_key(email: str) -> str:
    return f"{_EMAIL_PREFIX}:{email.lower()}"


def _ip_key(ip: str) -> str:
    return f"{_IP_PREFIX}:{ip}"


async def check_login_throttle(*, email: str, ip: str | None) -> None:
    """Reject the attempt up front if either counter is at the limit."""
    settings = get_settings()
    redis = get_redis()
    window = settings.login_throttle_window_seconds

    failures = await redis.get(_email_key(email))
    if failures is not None and int(failures) >= settings.login_max_failures:
        raise ProblemError(
            RATE_LIMITED,
            "Too many failed login attempts; try again later",
            headers={"Retry-After": str(window)},
        )

    if ip:
        ip_failures = await redis.get(_ip_key(ip))
        ip_limit = settings.login_max_failures * 10  # IP-wide limit is looser
        if ip_failures is not None and int(ip_failures) >= ip_limit:
            raise ProblemError(
                RATE_LIMITED,
                "Too many failed logins from this address",
                headers={"Retry-After": str(window)},
            )


async def record_login_failure(*, email: str, ip: str | None) -> None:
    """Increment both counters; arm the lockout TTL on the first failure.

    The TTL is fixed at `window` seconds from the FIRST failure (see module
    docstring): repeat failures inside the window keep the count but do not
    extend the expiry, so the locked-out attempt window never grows and never
    shrinks with continued hammering — it simply expires after `window`."""
    settings = get_settings()
    redis = get_redis()

    failures = await redis.incr(_email_key(email))
    if failures == 1:
        await redis.expire(_email_key(email), settings.login_throttle_window_seconds)

    if ip:
        ip_failures = await redis.incr(_ip_key(ip))
        if ip_failures == 1:
            await redis.expire(_ip_key(ip), settings.login_throttle_window_seconds)


async def record_login_success(*, email: str, ip: str | None) -> None:
    """Reset both counters after a successful login."""
    redis = get_redis()
    await redis.delete(_email_key(email))
    if ip:
        await redis.delete(_ip_key(ip))


# --- Per-user request rate limiting (Phase 8, spec §13.1: "global per-user
# default" plus moderate limits on sensitive endpoints). Fixed-window INCR
# counters in Redis; the limit is checked in the `require` dependency after
# authentication, so the key is the user id, not the IP.

_USER_PREFIX = "throttle:user"


async def check_user_rate_limit(*, user_id: str, sensitive: bool) -> None:
    """Count one authenticated request for this user; 429 when over the limit.

    `sensitive` routes (publish, correct, role/permission management, user
    deletion) share a much smaller budget than the default.
    """
    settings = get_settings()
    if settings.user_rate_limit_per_window == 0 and settings.sensitive_rate_limit_per_window == 0:
        return  # documented escape hatch: 0 disables the limiter (tests, incidents)
    redis = get_redis()
    window = settings.user_rate_window_seconds
    limit = (
        settings.sensitive_rate_limit_per_window
        if sensitive
        else settings.user_rate_limit_per_window
    )
    bucket = int(time() // window)
    key = f"{_USER_PREFIX}:{'sensitive' if sensitive else 'default'}:{user_id}:{bucket}"
    count = await redis.incr(key)
    if count == 1:
        await redis.expire(key, window + 1)
    if count > limit:
        raise ProblemError(
            RATE_LIMITED,
            "Too many requests; slow down",
            status=429,
        )
