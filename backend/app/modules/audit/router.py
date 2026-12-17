from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_system_admin, require_warehouse_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.audit.schemas import AuditLogRead
from app.modules.audit.service import list_audit_logs
from app.security.rbac import Permission, Principal

router = APIRouter(tags=["audit"])


@router.get(
    "/warehouses/{warehouse_id}/audit-logs",
    response_model=Page[AuditLogRead],
)
async def list_warehouse_audit_logs_endpoint(
    warehouse_id: int,
    entity_type: str | None = Query(None),
    entity_id: int | None = Query(None),
    actor_id: int | None = Query(None),
    action: str | None = Query(None),
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.AUDIT_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[AuditLogRead]:
    return await list_audit_logs(
        db,
        params,
        warehouse_id=warehouse_id,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor_id,
        action=action,
        from_date=from_date,
        to_date=to_date,
    )


@router.get("/audit-logs", response_model=Page[AuditLogRead])
async def list_global_audit_logs_endpoint(
    warehouse_id: int | None = Query(None),
    entity_type: str | None = Query(None),
    entity_id: int | None = Query(None),
    actor_id: int | None = Query(None),
    action: str | None = Query(None),
    from_date: datetime | None = Query(None),
    params: PageParams = Depends(),
    to_date: datetime | None = Query(None),
    _principal: Principal = require_system_admin(),
    db: AsyncSession = Depends(get_db),
) -> Page[AuditLogRead]:
    return await list_audit_logs(
        db,
        params,
        warehouse_id=warehouse_id,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor_id,
        action=action,
        from_date=from_date,
        to_date=to_date,
    )
