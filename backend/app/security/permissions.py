from collections.abc import Collection, Mapping
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import AppException


class Role(StrEnum):
    SUPER_ADMIN = "SUPER_ADMIN"
    ADMIN = "ADMIN"
    WAREHOUSE_MANAGER = "WAREHOUSE_MANAGER"
    INVENTORY_CLERK = "INVENTORY_CLERK"
    QC_INSPECTOR = "QC_INSPECTOR"
    SAMPLE_CUSTODIAN = "SAMPLE_CUSTODIAN"
    PROCUREMENT_STAFF = "PROCUREMENT_STAFF"
    SALES_STAFF = "SALES_STAFF"
    OPERATOR = "OPERATOR"


class Permission(StrEnum):
    USERS_MANAGE = "users:manage"
    WAREHOUSE_WRITE = "warehouse:write"
    WAREHOUSE_READ = "warehouse:read"
    CATALOG_WRITE = "catalog:write"
    CATALOG_READ = "catalog:read"
    PARTNERS_WRITE = "partners:write"
    PARTNERS_READ = "partners:read"
    INVENTORY_READ = "inventory:read"
    INVENTORY_TRANSFER = "inventory:transfer"
    INVENTORY_ADJUST = "inventory:adjust"
    CYCLE_COUNT_EXECUTE = "cycle_count:execute"
    CYCLE_COUNT_APPROVE = "cycle_count:approve"
    PO_WRITE = "po:write"
    PO_READ = "po:read"
    INBOUND_RECEIVE = "inbound:receive"
    INBOUND_QC = "inbound:qc"
    INBOUND_PUTAWAY = "inbound:putaway"
    SO_WRITE = "so:write"
    SO_READ = "so:read"
    OUTBOUND_PICK = "outbound:pick"
    OUTBOUND_SHIP = "outbound:ship"
    RETURN_PROCESS = "return:process"
    SAMPLE_WRITE = "sample:write"
    SAMPLE_LOAN = "sample:loan"
    SAMPLE_INSPECT = "sample:inspect"
    WAVE_MANAGE = "wave:manage"
    REPLENISHMENT_EXECUTE = "replenishment:execute"
    STO_MANAGE = "sto:manage"
    KITTING_MANAGE = "kitting:manage"
    AI_OPTIMIZE = "ai:optimize"
    SYSTEM_MANAGE = "system:manage"


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.SUPER_ADMIN: frozenset(Permission),
    Role.ADMIN: frozenset(p for p in Permission if p != Permission.SYSTEM_MANAGE),
    Role.WAREHOUSE_MANAGER: frozenset(
        p for p in Permission if p not in {Permission.USERS_MANAGE, Permission.SYSTEM_MANAGE}
    ),
    Role.INVENTORY_CLERK: frozenset({
        Permission.WAREHOUSE_READ, Permission.CATALOG_READ, Permission.PARTNERS_READ,
        Permission.INVENTORY_READ, Permission.INVENTORY_TRANSFER, Permission.CYCLE_COUNT_EXECUTE,
        Permission.PO_READ, Permission.INBOUND_RECEIVE, Permission.INBOUND_PUTAWAY,
        Permission.SO_READ, Permission.OUTBOUND_PICK, Permission.OUTBOUND_SHIP,
        Permission.WAVE_MANAGE, Permission.REPLENISHMENT_EXECUTE, Permission.STO_MANAGE,
        Permission.KITTING_MANAGE,
    }),
    Role.QC_INSPECTOR: frozenset({
        Permission.WAREHOUSE_READ, Permission.CATALOG_READ, Permission.CATALOG_WRITE,
        Permission.PARTNERS_READ, Permission.INVENTORY_READ, Permission.INBOUND_QC,
        Permission.SAMPLE_INSPECT,
    }),
    Role.SAMPLE_CUSTODIAN: frozenset({
        Permission.WAREHOUSE_READ, Permission.CATALOG_READ, Permission.PARTNERS_READ,
        Permission.INVENTORY_READ, Permission.SAMPLE_WRITE, Permission.SAMPLE_LOAN,
        Permission.SAMPLE_INSPECT,
    }),
    Role.PROCUREMENT_STAFF: frozenset({
        Permission.WAREHOUSE_READ, Permission.CATALOG_READ, Permission.CATALOG_WRITE,
        Permission.PARTNERS_READ, Permission.PARTNERS_WRITE, Permission.PO_WRITE, Permission.PO_READ,
    }),
    Role.SALES_STAFF: frozenset({
        Permission.WAREHOUSE_READ, Permission.CATALOG_READ, Permission.PARTNERS_READ,
        Permission.PARTNERS_WRITE, Permission.SO_WRITE, Permission.SO_READ, Permission.RETURN_PROCESS,
    }),
    Role.OPERATOR: frozenset({
        Permission.WAREHOUSE_READ, Permission.CATALOG_READ, Permission.PARTNERS_READ,
        Permission.INVENTORY_READ, Permission.INBOUND_RECEIVE, Permission.INBOUND_PUTAWAY,
        Permission.OUTBOUND_PICK, Permission.WAVE_MANAGE, Permission.REPLENISHMENT_EXECUTE,
    }),
}


def _as_role(role: str | Role) -> Role | None:
    try:
        return Role(role)
    except ValueError:
        return None


def has_permission(role: str | Role, permission: Permission) -> bool:
    r = _as_role(role)
    return r is not None and permission in ROLE_PERMISSIONS.get(r, frozenset())


def enforce_permission(role: str | Role, permission: Permission) -> None:
    if not has_permission(role, permission):
        raise AppException.forbidden("Insufficient permissions")


def is_super_admin(role: str | Role) -> bool:
    return _as_role(role) == Role.SUPER_ADMIN


def enforce_transition(
    current_status: object,
    new_status: object,
    transitions: Mapping[object, Collection[object]],
    entity_name: str = "Entity",
) -> None:
    if new_status not in transitions.get(current_status, ()):
        raise AppException.conflict(
            f"Invalid {entity_name} transition: {current_status} -> {new_status}"
        )


def get_allowed_warehouse_ids(
    role: str | Role,
    warehouse_ids: Collection[UUID] | None,
) -> list[UUID] | None:
    if _as_role(role) in {Role.ADMIN, Role.SUPER_ADMIN}:
        return None
    return list(warehouse_ids or ())


def enforce_warehouse_scope(
    role: str | Role,
    warehouse_ids: Collection[UUID] | None,
    target_warehouse_id: UUID | None,
) -> None:
    if target_warehouse_id is None or _as_role(role) in {Role.ADMIN, Role.SUPER_ADMIN}:
        return
    if target_warehouse_id not in (warehouse_ids or ()):
        raise AppException.forbidden("Warehouse access denied")


def resolve_warehouse_filter(
    role: str | Role,
    warehouse_ids: Collection[UUID] | None,
    requested_warehouse_id: UUID | None = None,
) -> list[UUID] | None:
    allowed = list(warehouse_ids or ())
    if _as_role(role) in {Role.ADMIN, Role.SUPER_ADMIN}:
        return [requested_warehouse_id] if requested_warehouse_id else None
    if requested_warehouse_id is None:
        return allowed
    if requested_warehouse_id not in allowed:
        raise AppException.forbidden("Warehouse access denied")
    return [requested_warehouse_id]
