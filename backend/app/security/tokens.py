from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import uuid4

import jwt

from app.core.config import settings

_ALGORITHM = "HS256"
_ISSUER = "wms-backend"
_AUDIENCE = "wms-api"

TokenType = Literal["access", "refresh"]


@dataclass(frozen=True, slots=True)
class TokenPayload:
    sub: int
    token_type: TokenType
    jti: str
    token_version: int
    iat: datetime
    exp: datetime


@dataclass(frozen=True, slots=True)
class IssuedToken:
    token: str
    jti: str
    expires_at: datetime


def _create_token(
    user_id: int,
    token_type: TokenType,
    expires_delta: timedelta,
    token_version: int,
) -> IssuedToken:
    if token_version < 1:
        raise ValueError("token_version must be >= 1")
    now = datetime.now(UTC)
    expires_at = now + expires_delta
    jti = uuid4().hex
    payload = {
        "sub": str(user_id),
        "type": token_type,
        "jti": jti,
        "tv": token_version,
        "iat": now,
        "exp": expires_at,
        "iss": _ISSUER,
        "aud": _AUDIENCE,
    }
    token = jwt.encode(payload, settings.JWT_SECRET.get_secret_value(), algorithm=_ALGORITHM)
    return IssuedToken(token=token, jti=jti, expires_at=expires_at)


def create_access_token(
    user_id: int,
    token_version: int = 1,
    *,
    expires_delta: timedelta | None = None,
) -> IssuedToken:
    delta = expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    return _create_token(user_id, "access", delta, token_version)


def create_refresh_token(user_id: int, token_version: int = 1) -> IssuedToken:
    return _create_token(
        user_id,
        "refresh",
        timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        token_version,
    )


def decode_token(token: str, expected_type: TokenType = "access") -> TokenPayload:
    raw = jwt.decode(
        token,
        settings.JWT_SECRET.get_secret_value(),
        algorithms=[_ALGORITHM],
        issuer=_ISSUER,
        audience=_AUDIENCE,
        options={"require": ["sub", "type", "jti", "tv", "iat", "exp"]},
    )
    if raw["type"] != expected_type:
        raise jwt.InvalidTokenError("Unexpected token type")
    return TokenPayload(
        sub=int(raw["sub"]),
        token_type=raw["type"],
        jti=str(raw["jti"]),
        token_version=int(raw["tv"]),
        iat=datetime.fromtimestamp(raw["iat"], UTC),
        exp=datetime.fromtimestamp(raw["exp"], UTC),
    )
