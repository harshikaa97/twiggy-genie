from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from pwdlib import PasswordHash

from app.core.config import Settings

_passwords = PasswordHash.recommended()


class Unauthorized(Exception):
    pass


def hash_password(password: str) -> str:
    return _passwords.hash(password)


def verify_password(password: str, digest: str) -> bool:
    return _passwords.verify(password, digest)


def signing_key(settings: Settings) -> str:
    key = settings.jwt_secret_key.get_secret_value() if settings.jwt_secret_key else ""
    markers = ("change", "replace", "placeholder", "example", "your-secret", "your_secret")
    if (
        len(key.strip().encode()) < 32
        or len(set(key)) < 8
        or any(s in key.lower() for s in markers)
    ):
        raise ValueError("Configure JWT_SECRET_KEY with a random secret of at least 32 bytes")
    return key


def access_token(user_id: UUID, settings: Settings) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id),
            "iat": now,
            "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
        },
        signing_key(settings),
        algorithm=settings.jwt_algorithm,
    )


def token_subject(token: str, settings: Settings) -> UUID:
    key = signing_key(settings)
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "iat", "exp"]},
        )
        if any(type(claims[field]) is not int for field in ("iat", "exp")):
            raise Unauthorized
        return UUID(claims["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError) as exc:
        raise Unauthorized from exc
