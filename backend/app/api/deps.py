import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.context import get_current_context
from app.core.database import get_db
from app.core.errors import UnauthorizedError
from app.modules.auth.service import resolve_principal
from app.security.rbac import (
    Permission,
    Principal,
    enforce_global_master_write,
    enforce_system_admin,
    enforce_warehouse_access,
    enforce_warehouse_permission,
    has_warehouse_permission,
)
from app.security.tokens import decode_token

_bearer = HTTPBearer(auto_error=False)


async def get_current_principal(
    db: AsyncSession = Depends(get_db),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Principal:
    if credentials is None:
        raise UnauthorizedError()

    try:
        payload = decode_token(credentials.credentials)
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token expired", "TOKEN_EXPIRED") from exc
    except (ValueError, jwt.InvalidTokenError, KeyError) as exc:
        raise UnauthorizedError("Invalid access token") from exc

    principal = await resolve_principal(db, payload)
    if (ctx := get_current_context()) is not None:
        ctx.user_id = principal.id
    if settings.ENABLE_RLS:
        wids = ",".join(str(w) for w in sorted(principal.warehouse_roles.keys()))
        await db.execute(
            text(
                "SELECT set_config('app.is_system_admin', :adm, true), "
                "set_config('app.warehouse_ids', :wids, true)"
            ),
            {"adm": "true" if principal.is_system_admin else "false", "wids": wids},
        )
    return principal


def require_system_admin():
    async def _guard(principal: Principal = Depends(get_current_principal)) -> Principal:
        enforce_system_admin(principal)
        return principal

    return Depends(_guard)


def require_warehouse_permission(permission: Permission):
    async def _guard(
        warehouse_id: int,
        principal: Principal = Depends(get_current_principal),
    ) -> Principal:
        enforce_warehouse_permission(principal, warehouse_id, permission)
        return principal

    return Depends(_guard)


def require_warehouse_access():
    async def _guard(
        warehouse_id: int,
        principal: Principal = Depends(get_current_principal),
    ) -> Principal:
        enforce_warehouse_access(principal, warehouse_id)
        return principal

    return Depends(_guard)


def require_global_master_write():
    async def _guard(principal: Principal = Depends(get_current_principal)) -> Principal:
        enforce_global_master_write(principal)
        return principal

    return Depends(_guard)


def require_system_admin_or_warehouse_permission(permission: Permission):
    async def _guard(
        warehouse_id: int,
        principal: Principal = Depends(get_current_principal),
    ) -> Principal:
        if not principal.is_system_admin and not has_warehouse_permission(
            principal, warehouse_id, permission
        ):
            enforce_warehouse_permission(principal, warehouse_id, permission)
        return principal

    return Depends(_guard)
