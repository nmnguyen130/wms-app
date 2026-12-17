from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ForbiddenError
from app.security.tokens import TokenPayload


class WarehouseRole(StrEnum):
    WAREHOUSE_MANAGER = "WAREHOUSE_MANAGER"
    SUPERVISOR = "SUPERVISOR"
    OPERATOR = "OPERATOR"
    QC_INSPECTOR = "QC_INSPECTOR"
    INVENTORY_CONTROLLER = "INVENTORY_CONTROLLER"
    PROCUREMENT = "PROCUREMENT"
    SALES = "SALES"
    DRIVER = "DRIVER"
    MAINTENANCE_TECH = "MAINTENANCE_TECH"
    VIEWER = "VIEWER"


class Permission(StrEnum):
    WAREHOUSE_READ = "warehouse:read"
    WAREHOUSE_WRITE = "warehouse:write"
    MASTER_DATA_READ = "master_data:read"
    MASTER_DATA_WRITE = "master_data:write"
    INVENTORY_READ = "inventory:read"
    INVENTORY_MOVE = "inventory:move"
    INVENTORY_ADJUST = "inventory:adjust"
    INVENTORY_ADJUST_APPROVE = "inventory:adjust_approve"
    INVENTORY_COUNT = "inventory:count"
    WORK_READ = "work:read"
    WORK_ASSIGN = "work:assign"
    WORK_EXECUTE = "work:execute"
    WORK_REVIEW = "work:review"
    INBOUND_READ = "inbound:read"
    INBOUND_WRITE = "inbound:write"
    INBOUND_RECEIVE = "inbound:receive"
    INBOUND_QC = "inbound:qc"
    OUTBOUND_READ = "outbound:read"
    OUTBOUND_WRITE = "outbound:write"
    OUTBOUND_PICK = "outbound:pick"
    OUTBOUND_PACK = "outbound:pack"
    OUTBOUND_SHIP = "outbound:ship"
    RETURNS_READ = "returns:read"
    RETURNS_WRITE = "returns:write"
    RETURNS_APPROVE = "returns:approve"
    MAINTENANCE_READ = "maintenance:read"
    MAINTENANCE_WRITE = "maintenance:write"
    MAINTENANCE_APPROVE = "maintenance:approve"
    MAINTENANCE_VERIFY = "maintenance:verify"
    MAINTENANCE_EXECUTE = "maintenance:execute"
    AUDIT_READ = "audit:read"
    AI_READ = "ai:read"
    AI_COPILOT = "ai:copilot"
    AI_MANAGE = "ai:manage"


_READ_ONLY = frozenset(
    {
        Permission.WAREHOUSE_READ,
        Permission.MASTER_DATA_READ,
        Permission.INVENTORY_READ,
        Permission.WORK_READ,
        Permission.INBOUND_READ,
        Permission.OUTBOUND_READ,
        Permission.RETURNS_READ,
        Permission.MAINTENANCE_READ,
        Permission.AUDIT_READ,
        Permission.AI_READ,
        Permission.AI_COPILOT,
    }
)

ROLE_PERMISSIONS: dict[WarehouseRole, frozenset[Permission]] = {
    WarehouseRole.WAREHOUSE_MANAGER: frozenset(Permission),
    WarehouseRole.SUPERVISOR: frozenset(Permission)
    - {
        Permission.WAREHOUSE_WRITE,
        Permission.RETURNS_APPROVE,
        Permission.MAINTENANCE_APPROVE,
    },
    WarehouseRole.OPERATOR: _READ_ONLY
    | frozenset(
        {
            Permission.INVENTORY_MOVE,
            Permission.INVENTORY_COUNT,
            Permission.WORK_EXECUTE,
            Permission.INBOUND_RECEIVE,
            Permission.OUTBOUND_PICK,
            Permission.OUTBOUND_PACK,
            Permission.OUTBOUND_SHIP,
            Permission.MAINTENANCE_WRITE,
        }
    ),
    WarehouseRole.QC_INSPECTOR: _READ_ONLY
    | frozenset(
        {
            Permission.INBOUND_QC,
            Permission.WORK_EXECUTE,
            Permission.RETURNS_WRITE,
            Permission.MAINTENANCE_WRITE,
        }
    ),
    WarehouseRole.INVENTORY_CONTROLLER: _READ_ONLY
    | frozenset(
        {
            Permission.MASTER_DATA_WRITE,
            Permission.INVENTORY_MOVE,
            Permission.INVENTORY_ADJUST,
            Permission.INVENTORY_COUNT,
            Permission.WORK_ASSIGN,
            Permission.MAINTENANCE_WRITE,
            Permission.AI_MANAGE,
        }
    ),
    WarehouseRole.PROCUREMENT: _READ_ONLY
    | frozenset(
        {
            Permission.MASTER_DATA_WRITE,
            Permission.INBOUND_WRITE,
            Permission.RETURNS_WRITE,
            Permission.MAINTENANCE_WRITE,
        }
    ),
    WarehouseRole.SALES: _READ_ONLY
    | frozenset(
        {
            Permission.MASTER_DATA_WRITE,
            Permission.OUTBOUND_WRITE,
            Permission.RETURNS_WRITE,
            Permission.MAINTENANCE_WRITE,
        }
    ),
    WarehouseRole.DRIVER: _READ_ONLY
    | frozenset(
        {
            Permission.OUTBOUND_SHIP,
            Permission.MAINTENANCE_WRITE,
        }
    ),
    WarehouseRole.MAINTENANCE_TECH: _READ_ONLY
    | frozenset(
        {
            Permission.MAINTENANCE_WRITE,
            Permission.MAINTENANCE_EXECUTE,
        }
    ),
    WarehouseRole.VIEWER: _READ_ONLY,
}


@dataclass(frozen=True, slots=True)
class Principal:
    id: int
    is_system_admin: bool = False
    warehouse_roles: Mapping[int, frozenset[WarehouseRole]] = field(default_factory=dict)


class PrincipalResolver(Protocol):
    async def __call__(self, db: AsyncSession, payload: TokenPayload) -> Principal: ...


def has_warehouse_access(principal: Principal, warehouse_id: int) -> bool:
    return bool(principal.warehouse_roles.get(warehouse_id))


def has_warehouse_role(principal: Principal, warehouse_id: int, role: WarehouseRole) -> bool:
    return role in principal.warehouse_roles.get(warehouse_id, frozenset())


def enforce_warehouse_access(principal: Principal, warehouse_id: int) -> None:
    if not has_warehouse_access(principal, warehouse_id):
        raise ForbiddenError("Warehouse access required")


def has_global_master_write(principal: Principal) -> bool:
    if principal.is_system_admin:
        return True
    return any(
        Permission.MASTER_DATA_WRITE in ROLE_PERMISSIONS[role]
        for roles in principal.warehouse_roles.values()
        for role in roles
    )


def enforce_global_master_write(principal: Principal) -> None:
    if not has_global_master_write(principal):
        raise ForbiddenError("Master data write privileges required")


def has_warehouse_permission(
    principal: Principal,
    warehouse_id: int,
    permission: Permission,
) -> bool:
    roles = principal.warehouse_roles.get(warehouse_id, frozenset())
    return any(permission in ROLE_PERMISSIONS[role] for role in roles)


def enforce_warehouse_permission(
    principal: Principal,
    warehouse_id: int,
    permission: Permission,
) -> None:
    if not has_warehouse_permission(principal, warehouse_id, permission):
        raise ForbiddenError("Insufficient warehouse permissions")


def enforce_system_admin(principal: Principal) -> None:
    if not principal.is_system_admin:
        raise ForbiddenError("System administrator privileges required")


def enforce_distinct_actor(
    actor_id: int,
    other_actor_id: int | None,
    detail: str = "Segregation of duties violation",
) -> None:
    if other_actor_id is not None and actor_id == other_actor_id:
        raise ForbiddenError(detail)
