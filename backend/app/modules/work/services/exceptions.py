from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.warehouses.service import next_doc_code
from app.modules.work.models import OperationException
from app.modules.work.schemas import (
    ExceptionCreate,
    OperationExceptionRead,
    ResolveExceptionRequest,
)


async def create_exception_record(
    db: AsyncSession,
    *,
    warehouse_id: int,
    exception_type: str,
    description: str,
    reported_by: int,
    work_order_id: int | None = None,
    work_task_id: int | None = None,
    receipt_line_id: int | None = None,
    shipment_id: int | None = None,
    product_id: int | None = None,
    lot_id: int | None = None,
    location_id: int | None = None,
    expected_qty: Decimal | None = None,
    actual_qty: Decimal | None = None,
) -> OperationException:
    code = await next_doc_code(db, warehouse_id, "EXC")
    exc = OperationException(
        warehouse_id=warehouse_id,
        code=code,
        exception_type=exception_type,
        status="OPEN",
        work_order_id=work_order_id,
        work_task_id=work_task_id,
        receipt_line_id=receipt_line_id,
        shipment_id=shipment_id,
        product_id=product_id,
        lot_id=lot_id,
        location_id=location_id,
        expected_qty=expected_qty,
        actual_qty=actual_qty,
        description=description,
        reported_by=reported_by,
    )
    db.add(exc)
    await db.flush()
    return exc


async def list_exceptions(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    status: str | None = None,
    exception_type: str | None = None,
    work_order_id: int | None = None,
) -> Page[OperationExceptionRead]:
    stmt = select(OperationException).where(OperationException.warehouse_id == warehouse_id)
    if status is not None:
        stmt = stmt.where(OperationException.status == status)
    if exception_type is not None:
        stmt = stmt.where(OperationException.exception_type == exception_type)
    if work_order_id is not None:
        stmt = stmt.where(OperationException.work_order_id == work_order_id)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(OperationException.reported_at.desc(), OperationException.id.desc())
                .offset(params.offset)
                .limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([OperationExceptionRead.model_validate(r) for r in rows], total, params)


async def get_exception(
    db: AsyncSession, warehouse_id: int, exception_id: int, *, lock: bool = False
) -> OperationException:
    stmt = select(OperationException).where(
        OperationException.warehouse_id == warehouse_id,
        OperationException.id == exception_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    exc = (await db.execute(stmt)).scalar_one_or_none()
    if exc is None:
        raise NotFoundError(f"Exception {exception_id} not found")
    return exc


async def report_exception(
    db: AsyncSession, warehouse_id: int, data: ExceptionCreate, actor_id: int
) -> OperationExceptionRead:
    exc = await create_exception_record(
        db,
        warehouse_id=warehouse_id,
        exception_type=data.exception_type,
        description=data.description,
        reported_by=actor_id,
        work_order_id=data.work_order_id,
        work_task_id=data.work_task_id,
        receipt_line_id=data.receipt_line_id,
        shipment_id=data.shipment_id,
        product_id=data.product_id,
        lot_id=data.lot_id,
        location_id=data.location_id,
        expected_qty=data.expected_qty,
        actual_qty=data.actual_qty,
    )
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="operation_exception",
        entity_id=exc.id,
        action="REPORT",
        warehouse_id=warehouse_id,
        to_status="OPEN",
        details={"exception_type": exc.exception_type},
    )
    await db.refresh(exc)
    return OperationExceptionRead.model_validate(exc)


async def resolve_exception(
    db: AsyncSession,
    warehouse_id: int,
    exception_id: int,
    data: ResolveExceptionRequest,
    actor_id: int,
) -> OperationExceptionRead:
    exc = await get_exception(db, warehouse_id, exception_id, lock=True)
    if exc.status != "OPEN":
        raise ConflictError(f"Cannot resolve exception in status {exc.status}")
    exc.status = "RESOLVED"
    exc.resolution_type = data.resolution_type
    exc.resolution_note = data.resolution_note.strip()
    exc.adjustment_id = data.adjustment_id
    exc.resolved_by = actor_id
    exc.resolved_at = datetime.now(UTC)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="operation_exception",
        entity_id=exc.id,
        action="RESOLVE",
        warehouse_id=warehouse_id,
        from_status="OPEN",
        to_status="RESOLVED",
        details={"resolution_type": exc.resolution_type},
    )
    await db.refresh(exc)
    return OperationExceptionRead.model_validate(exc)


async def dismiss_exception(
    db: AsyncSession,
    warehouse_id: int,
    exception_id: int,
    resolution_note: str,
    actor_id: int,
) -> OperationExceptionRead:
    exc = await get_exception(db, warehouse_id, exception_id, lock=True)
    if exc.status != "OPEN":
        raise ConflictError(f"Cannot dismiss exception in status {exc.status}")
    exc.status = "DISMISSED"
    exc.resolution_note = resolution_note.strip()
    exc.resolved_by = actor_id
    exc.resolved_at = datetime.now(UTC)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="operation_exception",
        entity_id=exc.id,
        action="DISMISS",
        warehouse_id=warehouse_id,
        from_status="OPEN",
        to_status="DISMISSED",
    )
    await db.refresh(exc)
    return OperationExceptionRead.model_validate(exc)
