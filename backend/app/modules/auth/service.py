from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError, UnauthorizedError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.models import RefreshToken, User, UserWarehouseRole
from app.modules.auth.schemas import (
    MeResponse,
    TokenResponse,
    UserCreate,
    UserDetailRead,
    UserRead,
    UserUpdate,
    WarehouseMemberRead,
)
from app.modules.warehouses.service import get_warehouse
from app.security.passwords import hash_password, verify_password
from app.security.rbac import ROLE_PERMISSIONS, Principal, WarehouseRole
from app.security.tokens import (
    TokenPayload,
    create_access_token,
    create_refresh_token,
    decode_token,
)

_MAX_FAILED_ATTEMPTS = 5
_LOCKOUT_DURATION = timedelta(minutes=15)


async def load_user_warehouse_roles(
    db: AsyncSession, user_id: int
) -> dict[int, frozenset[WarehouseRole]]:
    rows = (
        await db.execute(
            select(UserWarehouseRole.warehouse_id, UserWarehouseRole.role).where(
                UserWarehouseRole.user_id == user_id
            )
        )
    ).all()
    grouped: dict[int, set[WarehouseRole]] = defaultdict(set)
    for wh_id, role_str in rows:
        grouped[wh_id].add(WarehouseRole(role_str))
    return {wh_id: frozenset(roles) for wh_id, roles in grouped.items()}


async def resolve_principal(db: AsyncSession, payload: TokenPayload) -> Principal:
    user = await db.get(User, payload.sub)
    if (
        user is None
        or not user.is_active
        or user.is_service_account
        or user.token_version != payload.token_version
    ):
        raise UnauthorizedError("Token is no longer valid")

    wh_roles = await load_user_warehouse_roles(db, user.id)
    return Principal(
        id=user.id,
        is_system_admin=user.is_system_admin,
        warehouse_roles=wh_roles,
    )


async def get_service_account_id(db: AsyncSession) -> int:
    user_id = (
        await db.execute(
            select(User.id)
            .where(User.is_service_account.is_(True), User.is_active.is_(True))
            .order_by(User.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if user_id is None:
        raise NotFoundError("System service account not configured")
    return int(user_id)


async def _issue_token_pair(db: AsyncSession, user: User) -> TokenResponse:
    access = create_access_token(user.id, user.token_version)
    refresh = create_refresh_token(user.id, user.token_version)
    db.add(
        RefreshToken(
            jti=UUID(refresh.jti),
            user_id=user.id,
            expires_at=refresh.expires_at,
        )
    )
    await db.flush()
    return TokenResponse(
        access_token=access.token,
        refresh_token=refresh.token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


async def login(db: AsyncSession, email: str, password: str) -> TokenResponse:
    norm_email = email.strip().lower()
    user = (
        await db.execute(select(User).where(func.lower(User.email) == norm_email).with_for_update())
    ).scalar_one_or_none()

    if user is None or user.is_service_account:
        raise UnauthorizedError("Invalid email or password")
    if not user.is_active:
        raise UnauthorizedError("Account is deactivated")

    now = datetime.now(UTC)
    if user.locked_until is not None and user.locked_until > now:
        raise UnauthorizedError("Account is temporarily locked due to failed logins")

    if not user.password_hash or not verify_password(password, user.password_hash):
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= _MAX_FAILED_ATTEMPTS:
            user.locked_until = now + _LOCKOUT_DURATION
        await db.flush()
        raise UnauthorizedError("Invalid email or password")

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    await db.flush()
    return await _issue_token_pair(db, user)


async def refresh_session(db: AsyncSession, refresh_token_str: str) -> TokenResponse:
    try:
        payload = decode_token(refresh_token_str, expected_type="refresh")
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Refresh token expired", "TOKEN_EXPIRED") from exc
    except (ValueError, jwt.InvalidTokenError, KeyError) as exc:
        raise UnauthorizedError("Invalid refresh token") from exc

    jti = UUID(payload.jti)
    token_row = (
        await db.execute(select(RefreshToken).where(RefreshToken.jti == jti).with_for_update())
    ).scalar_one_or_none()
    if token_row is None:
        raise UnauthorizedError("Invalid refresh token")

    user = await db.get(User, token_row.user_id)
    if user is None or not user.is_active or user.is_service_account:
        raise UnauthorizedError("User is inactive")

    now = datetime.now(UTC)
    if token_row.revoked_at is not None:
        # Refresh token reuse detected — revoke all active sessions for this user
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        user.token_version += 1
        await db.flush()
        raise UnauthorizedError("Refresh token reuse detected; all sessions revoked")

    if token_row.expires_at <= now or user.token_version != payload.token_version:
        raise UnauthorizedError("Refresh token expired or invalidated")

    token_row.revoked_at = now
    await db.flush()
    return await _issue_token_pair(db, user)


async def logout(db: AsyncSession, user_id: int, refresh_token_str: str | None) -> None:
    if not refresh_token_str:
        return
    try:
        payload = decode_token(refresh_token_str, expected_type="refresh")
    except (ValueError, jwt.InvalidTokenError, KeyError):
        return
    if payload.sub != user_id:
        return
    jti = UUID(payload.jti)
    await db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.jti == jti,
            RefreshToken.user_id == user_id,
            RefreshToken.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(UTC))
    )


async def logout_all(db: AsyncSession, user_id: int) -> None:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError("User not found")
    now = datetime.now(UTC)
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    user.token_version += 1
    await db.flush()


async def get_me(db: AsyncSession, principal: Principal) -> MeResponse:
    user = await db.get(User, principal.id)
    if user is None:
        raise NotFoundError("User not found")
    wh_roles = {
        wh_id: sorted(roles, key=lambda r: r.value)
        for wh_id, roles in principal.warehouse_roles.items()
    }
    perms = {
        wh_id: sorted({p.value for r in roles for p in ROLE_PERMISSIONS[r]})
        for wh_id, roles in principal.warehouse_roles.items()
    }
    base = UserRead.model_validate(user)
    return MeResponse(
        **base.model_dump(),
        warehouse_roles=wh_roles,
        permissions_by_warehouse=perms,
    )


async def change_password(
    db: AsyncSession, user_id: int, current_password: str, new_password: str
) -> None:
    user = await db.get(User, user_id)
    if user is None or user.is_service_account:
        raise NotFoundError("User not found")
    if not user.password_hash or not verify_password(current_password, user.password_hash):
        raise BadRequestError("Current password is incorrect")
    user.password_hash = hash_password(new_password)
    user.token_version += 1
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await db.flush()
    await record_audit(
        db,
        actor_id=user_id,
        entity_type="user",
        entity_id=user_id,
        action="CHANGE_PASSWORD",
    )


async def list_users(
    db: AsyncSession,
    params: PageParams,
    *,
    search: str | None = None,
    is_active: bool | None = None,
    warehouse_id: int | None = None,
    role: WarehouseRole | None = None,
) -> Page[UserRead]:
    stmt = select(User).where(User.is_service_account.is_(False))
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            User.email.ilike(term) | User.full_name.ilike(term) | User.employee_code.ilike(term)
        )
    if is_active is not None:
        stmt = stmt.where(User.is_active == is_active)
    if warehouse_id is not None or role is not None:
        sub = select(UserWarehouseRole.user_id)
        if warehouse_id is not None:
            sub = sub.where(UserWarehouseRole.warehouse_id == warehouse_id)
        if role is not None:
            sub = sub.where(UserWarehouseRole.role == role.value)
        stmt = stmt.where(User.id.in_(sub))

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (await db.execute(stmt.order_by(User.id.asc()).offset(params.offset).limit(params.limit)))
        .scalars()
        .all()
    )
    return paginate([UserRead.model_validate(r) for r in rows], total, params)


async def create_user(db: AsyncSession, data: UserCreate, actor_id: int) -> User:
    norm_email = data.email.strip().lower()
    if (
        await db.execute(select(User.id).where(func.lower(User.email) == norm_email))
    ).scalar_one_or_none() is not None:
        raise ConflictError(f"Email '{norm_email}' is already registered")
    if (
        data.employee_code
        and (
            await db.execute(select(User.id).where(User.employee_code == data.employee_code))
        ).scalar_one_or_none()
        is not None
    ):
        raise ConflictError(f"Employee code '{data.employee_code}' already exists")

    user = User(
        email=norm_email,
        password_hash=hash_password(data.password),
        full_name=data.full_name.strip(),
        employee_code=data.employee_code,
        phone=data.phone,
        is_system_admin=data.is_system_admin,
    )
    db.add(user)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="user",
        entity_id=user.id,
        action="CREATE",
        details={"email": user.email, "is_system_admin": user.is_system_admin},
    )
    await db.refresh(user)
    return user


async def get_user_detail(db: AsyncSession, user_id: int) -> UserDetailRead:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError(f"User {user_id} not found")
    wh_roles = await load_user_warehouse_roles(db, user.id)
    base = UserRead.model_validate(user)
    return UserDetailRead(
        **base.model_dump(),
        warehouse_roles={k: sorted(v, key=lambda r: r.value) for k, v in wh_roles.items()},
    )


async def update_user(db: AsyncSession, user_id: int, data: UserUpdate, actor_id: int) -> User:
    user = await db.get(User, user_id)
    if user is None or user.is_service_account:
        raise NotFoundError(f"User {user_id} not found")

    if data.employee_code is not None and data.employee_code != user.employee_code:
        dup = (
            await db.execute(
                select(User.id).where(User.employee_code == data.employee_code, User.id != user_id)
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(f"Employee code '{data.employee_code}' already exists")

    changes: dict[str, object] = {}
    for field in ("full_name", "employee_code", "phone", "is_system_admin", "is_active"):
        val = getattr(data, field)
        if val is not None and getattr(user, field) != val:
            changes[field] = {"from": getattr(user, field), "to": val}
            setattr(user, field, val)

    if data.is_active is False:
        user.token_version += 1
        await db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )

    if changes:
        await db.flush()
        await record_audit(
            db,
            actor_id=actor_id,
            entity_type="user",
            entity_id=user.id,
            action="UPDATE",
            details=changes,
        )
        await db.refresh(user)
    return user


async def unlock_user(db: AsyncSession, user_id: int, actor_id: int) -> User:
    user = await db.get(User, user_id)
    if user is None:
        raise NotFoundError(f"User {user_id} not found")
    user.failed_login_attempts = 0
    user.locked_until = None
    await db.flush()
    await record_audit(
        db, actor_id=actor_id, entity_type="user", entity_id=user_id, action="UNLOCK"
    )
    await db.refresh(user)
    return user


async def reset_user_password(
    db: AsyncSession, user_id: int, new_password: str, actor_id: int
) -> None:
    user = await db.get(User, user_id)
    if user is None or user.is_service_account:
        raise NotFoundError(f"User {user_id} not found")
    user.password_hash = hash_password(new_password)
    user.token_version += 1
    user.failed_login_attempts = 0
    user.locked_until = None
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )
    await db.flush()
    await record_audit(
        db, actor_id=actor_id, entity_type="user", entity_id=user_id, action="RESET_PASSWORD"
    )


async def list_warehouse_members(db: AsyncSession, warehouse_id: int) -> list[WarehouseMemberRead]:
    await get_warehouse(db, warehouse_id)
    rows = (
        await db.execute(
            select(User, UserWarehouseRole.role)
            .join(UserWarehouseRole, UserWarehouseRole.user_id == User.id)
            .where(UserWarehouseRole.warehouse_id == warehouse_id)
            .order_by(User.id.asc(), UserWarehouseRole.role.asc())
        )
    ).all()

    members: dict[int, WarehouseMemberRead] = {}
    for user, role_str in rows:
        if user.id not in members:
            members[user.id] = WarehouseMemberRead(
                user_id=user.id,
                email=user.email,
                full_name=user.full_name,
                employee_code=user.employee_code,
                is_active=user.is_active,
                roles=[],
            )
        members[user.id].roles.append(WarehouseRole(role_str))
    return list(members.values())


async def set_user_warehouse_roles(
    db: AsyncSession,
    warehouse_id: int,
    user_id: int,
    roles: list[WarehouseRole],
    actor_id: int,
) -> list[WarehouseRole]:
    await get_warehouse(db, warehouse_id)
    user = await db.get(User, user_id)
    if user is None or user.is_service_account:
        raise NotFoundError(f"User {user_id} not found")

    existing_rows = (
        (
            await db.execute(
                select(UserWarehouseRole).where(
                    UserWarehouseRole.warehouse_id == warehouse_id,
                    UserWarehouseRole.user_id == user_id,
                )
            )
        )
        .scalars()
        .all()
    )
    old_roles = sorted(r.role for r in existing_rows)
    desired = {r.value for r in roles}

    for row in existing_rows:
        if row.role not in desired:
            await db.delete(row)

    existing_set = {r.role for r in existing_rows}
    for role_val in desired - existing_set:
        db.add(UserWarehouseRole(user_id=user_id, warehouse_id=warehouse_id, role=role_val))

    await db.flush()
    new_roles = sorted(desired)
    if old_roles != new_roles:
        await record_audit(
            db,
            actor_id=actor_id,
            entity_type="user_warehouse_roles",
            entity_id=user_id,
            action="SET_ROLES",
            warehouse_id=warehouse_id,
            details={"from": old_roles, "to": new_roles},
        )
    return [WarehouseRole(r) for r in new_roles]
