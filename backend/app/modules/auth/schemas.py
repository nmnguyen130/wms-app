from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.security.rbac import WarehouseRole


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=256)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1)


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=256)
    full_name: str = Field(..., min_length=1, max_length=200)
    employee_code: str | None = Field(None, max_length=64)
    phone: str | None = Field(None, max_length=50)
    is_system_admin: bool = False


class UserUpdate(BaseModel):
    full_name: str | None = Field(None, min_length=1, max_length=200)
    employee_code: str | None = Field(None, max_length=64)
    phone: str | None = Field(None, max_length=50)
    is_system_admin: bool | None = None
    is_active: bool | None = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=256)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    employee_code: str | None
    phone: str | None
    is_system_admin: bool
    is_service_account: bool
    is_active: bool
    locked_until: datetime | None
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UserDetailRead(UserRead):
    warehouse_roles: dict[int, list[WarehouseRole]] = Field(default_factory=dict)


class MeResponse(UserDetailRead):
    permissions_by_warehouse: dict[int, list[str]] = Field(default_factory=dict)


class WarehouseMemberRead(BaseModel):
    user_id: int
    email: str
    full_name: str
    employee_code: str | None
    is_active: bool
    roles: list[WarehouseRole]


class SetWarehouseRolesRequest(BaseModel):
    roles: list[WarehouseRole]
