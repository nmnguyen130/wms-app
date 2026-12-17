from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.warehouses.models import DocumentCounter, Warehouse
from app.modules.warehouses.schemas import WarehouseCreate, WarehouseRead, WarehouseUpdate
from app.security.rbac import Principal


async def next_doc_code(db: AsyncSession, warehouse_id: int, doc_type: str) -> str:
    """Atomically increment and return the next document code for a warehouse/year."""
    year = datetime.now(UTC).year
    stmt = (
        pg_insert(DocumentCounter)
        .values(warehouse_id=warehouse_id, doc_type=doc_type, period_year=year, last_number=1)
        .on_conflict_do_update(
            index_elements=[
                DocumentCounter.warehouse_id,
                DocumentCounter.doc_type,
                DocumentCounter.period_year,
            ],
            set_={"last_number": DocumentCounter.last_number + 1},
        )
        .returning(DocumentCounter.last_number)
    )
    seq = int((await db.execute(stmt)).scalar_one())
    return f"{doc_type}-{year}-{seq:06d}"


async def list_warehouses(
    db: AsyncSession,
    principal: Principal,
    params: PageParams,
    *,
    is_active: bool | None = None,
) -> Page[WarehouseRead]:
    stmt = select(Warehouse)
    if not principal.is_system_admin:
        wh_ids = list(principal.warehouse_roles.keys())
        if not wh_ids:
            return paginate([], 0, params)
        stmt = stmt.where(Warehouse.id.in_(wh_ids))
    if is_active is not None:
        stmt = stmt.where(Warehouse.is_active == is_active)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Warehouse.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([WarehouseRead.model_validate(r) for r in rows], total, params)


async def get_warehouse(db: AsyncSession, warehouse_id: int) -> Warehouse:
    wh = await db.get(Warehouse, warehouse_id)
    if wh is None:
        raise NotFoundError(f"Warehouse {warehouse_id} not found")
    return wh


async def create_warehouse(
    db: AsyncSession,
    data: WarehouseCreate,
    actor_id: int,
) -> Warehouse:
    exists = (
        await db.execute(select(Warehouse.id).where(Warehouse.code == data.code))
    ).scalar_one_or_none()
    if exists is not None:
        raise ConflictError(f"Warehouse code '{data.code}' already exists")

    wh = Warehouse(
        code=data.code,
        name=data.name,
        address=data.address,
        timezone=data.timezone,
        allows_self_assignment=data.allows_self_assignment,
    )
    db.add(wh)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="warehouse",
        entity_id=wh.id,
        action="CREATE",
        warehouse_id=wh.id,
        details={"code": wh.code, "name": wh.name},
    )
    await db.refresh(wh)
    return wh


async def update_warehouse(
    db: AsyncSession,
    warehouse_id: int,
    data: WarehouseUpdate,
    actor_id: int,
) -> Warehouse:
    wh = await get_warehouse(db, warehouse_id)
    changes: dict[str, object] = {}
    for field in ("name", "address", "timezone", "allows_self_assignment", "is_active"):
        val = getattr(data, field)
        if val is not None and getattr(wh, field) != val:
            changes[field] = {"from": getattr(wh, field), "to": val}
            setattr(wh, field, val)

    if changes:
        await db.flush()
        await record_audit(
            db,
            actor_id=actor_id,
            entity_type="warehouse",
            entity_id=wh.id,
            action="UPDATE",
            warehouse_id=wh.id,
            details=changes,
        )
        await db.refresh(wh)
    return wh
