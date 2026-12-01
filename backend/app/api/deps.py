from collections.abc import AsyncGenerator
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import get_current_context
from app.core.database import get_db, owner_session_factory, session_factory
from app.core.exceptions import AppException
from app.core.security import decode_token
from app.modules.auth.model import User
from app.security.permissions import Permission, enforce_permission, is_super_admin

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if credentials is None:
        raise AppException.unauthorized()

    try:
        payload = decode_token(credentials.credentials)
        user_id = UUID(payload["sub"])
        token_version = int(payload["tv"])
    except jwt.ExpiredSignatureError:
        raise AppException.unauthorized(
            "Access token has expired",
            error_code="TOKEN_EXPIRED",
        )
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
        raise AppException.unauthorized("Invalid access token")

    user = await db.get(User, user_id)
    if user is None or not user.is_active or user.token_version != token_version:
        raise AppException.unauthorized("User is inactive or session invalidated")

    context = get_current_context()
    if context is not None:
        context.user_id = user.id

    return user


def require_permission(permission: Permission):
    async def guard(current_user: User = Depends(get_current_user)) -> User:
        enforce_permission(current_user.role, permission)
        return current_user

    return guard


async def get_db_for_user(
    current_user: User = Depends(get_current_user),
) -> AsyncGenerator[AsyncSession, None]:
    """SUPER_ADMIN -> owner engine; others -> app engine."""
    factory = owner_session_factory if is_super_admin(current_user.role) else session_factory
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
