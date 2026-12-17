from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_principal,
    require_system_admin,
    require_system_admin_or_warehouse_permission,
    require_warehouse_permission,
)
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.auth.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    LogoutRequest,
    MeResponse,
    RefreshRequest,
    ResetPasswordRequest,
    SetWarehouseRolesRequest,
    TokenResponse,
    UserCreate,
    UserDetailRead,
    UserRead,
    UserUpdate,
    WarehouseMemberRead,
)
from app.modules.auth.service import (
    change_password,
    create_user,
    get_me,
    get_user_detail,
    list_users,
    list_warehouse_members,
    login,
    logout,
    logout_all,
    refresh_session,
    reset_user_password,
    set_user_warehouse_roles,
    unlock_user,
    update_user,
)
from app.security.rbac import Permission, Principal, WarehouseRole

router = APIRouter(tags=["auth"])


@router.post("/auth/login", response_model=TokenResponse)
async def login_endpoint(
    body: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    return await login(db, body.email, body.password)


@router.post("/auth/refresh", response_model=TokenResponse)
async def refresh_endpoint(
    body: RefreshRequest,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    return await refresh_session(db, body.refresh_token)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout_endpoint(
    body: LogoutRequest | None = None,
    principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> None:
    await logout(db, principal.id, body.refresh_token if body else None)


@router.post("/auth/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all_endpoint(
    principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> None:
    await logout_all(db, principal.id)


@router.get("/auth/me", response_model=MeResponse)
async def me_endpoint(
    principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> MeResponse:
    return await get_me(db, principal)


@router.post("/auth/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password_endpoint(
    body: ChangePasswordRequest,
    principal: Principal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> None:
    await change_password(db, principal.id, body.current_password, body.new_password)


@router.get("/users", response_model=Page[UserRead])
async def list_users_endpoint(
    search: str | None = Query(None),
    is_active: bool | None = Query(None),
    warehouse_id: int | None = Query(None),
    role: WarehouseRole | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> Page[UserRead]:
    return await list_users(
        db, params, search=search, is_active=is_active, warehouse_id=warehouse_id, role=role
    )


@router.post("/users", response_model=UserRead, status_code=status.HTTP_201_CREATED)
async def create_user_endpoint(
    body: UserCreate,
    principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    user = await create_user(db, body, principal.id)
    return UserRead.model_validate(user)


@router.get("/users/{user_id}", response_model=UserDetailRead)
async def get_user_endpoint(
    user_id: int,
    _principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> UserDetailRead:
    return await get_user_detail(db, user_id)


@router.patch("/users/{user_id}", response_model=UserRead)
async def update_user_endpoint(
    user_id: int,
    body: UserUpdate,
    principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    user = await update_user(db, user_id, body, principal.id)
    return UserRead.model_validate(user)


@router.post("/users/{user_id}/unlock", response_model=UserRead)
async def unlock_user_endpoint(
    user_id: int,
    principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> UserRead:
    user = await unlock_user(db, user_id, principal.id)
    return UserRead.model_validate(user)


@router.post("/users/{user_id}/reset-password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_password_endpoint(
    user_id: int,
    body: ResetPasswordRequest,
    principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> None:
    await reset_user_password(db, user_id, body.new_password, principal.id)


@router.get("/warehouses/{warehouse_id}/members", response_model=list[WarehouseMemberRead])
async def list_warehouse_members_endpoint(
    warehouse_id: int,
    _principal: Principal = require_warehouse_permission(Permission.WAREHOUSE_READ),
    db: AsyncSession = Depends(get_db),
) -> list[WarehouseMemberRead]:
    return await list_warehouse_members(db, warehouse_id)


@router.put(
    "/warehouses/{warehouse_id}/members/{user_id}/roles",
    response_model=list[WarehouseRole],
)
async def set_warehouse_roles_endpoint(
    warehouse_id: int,
    user_id: int,
    body: SetWarehouseRolesRequest,
    principal: Principal = require_system_admin_or_warehouse_permission(Permission.WAREHOUSE_WRITE),
    db: AsyncSession = Depends(get_db),
) -> list[WarehouseRole]:
    return await set_user_warehouse_roles(db, warehouse_id, user_id, body.roles, principal.id)
