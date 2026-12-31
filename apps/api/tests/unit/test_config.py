"""JWT-secret strength gate in platform.config (Phase 8 hardening).

The signing key is HS256 — a staging/prod boot with a key shorter than 32
bytes is a misconfiguration (a dev placeholder left in, or a truncated
secret). The validator rejects it at boot with an actionable message instead
of silently signing forgeable tokens. The dev default stays short on purpose.
"""

import pytest
from pydantic import ValidationError

from app.platform.config import Settings


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_dev_default_is_a_placeholder_and_is_accepted() -> None:
    # The shipped default is deliberately short and dev-only; the gate only
    # arms when the environment names a deploy target.
    s = Settings(_env_file=None)
    assert s.environment == "dev"
    assert len(s.jwt_secret.encode("utf-8")) < 32


def test_prod_rejects_a_short_secret() -> None:
    with pytest.raises(ValidationError):
        _settings(environment="prod", jwt_secret="dev-only-change-me")


def test_staging_rejects_a_short_secret() -> None:
    with pytest.raises(ValidationError):
        _settings(environment="staging", jwt_secret="short-key")


def test_prod_accepts_a_32_byte_secret() -> None:
    long_key = "x" * 32
    s = _settings(environment="prod", jwt_secret=long_key)
    assert s.jwt_secret == long_key


def test_dev_accepts_a_short_secret() -> None:
    # Non-deploy environments are allowed to keep dev placeholders — the
    # whole point is that local work is not blocked, only deploys are.
    s = _settings(environment="dev", jwt_secret="still-short")
    assert s.jwt_secret == "still-short"
