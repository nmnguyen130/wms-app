from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db, run_with_retry
from app.core.pagination import Page, PageParams
from app.modules.work.schemas import (
    AssignWorkOrderRequest,
    CancelWorkOrderRequest,
    CloseShortWorkOrderRequest,
    CompleteTaskRequest,
    DismissExceptionRequest,
    ExceptionCreate,
    MoveWorkOrderCreate,
    OperationExceptionRead,
    ResolveExceptionRequest,
    ReviewWorkOrderRequest,
    SkipTaskRequest,
    UserWorkloadRead,
    WorkOrderDetailRead,
    WorkOrderRead,
    WorkOrderUpdate,
    WorkTaskRead,
)
from app.modules.work.services import (
    assign_work_order,
    cancel_task,
    cancel_work_order,
    claim_next_work_order,
    close_short_work_order,
    complete_task,
    complete_work_order,
    create_move_work_order,
    dismiss_exception,
    get_exception,
    get_work_order_detail,
    get_workload,
    list_exceptions,
    list_my_work,
    list_work_orders,
    report_exception,
    resolve_exception,
    retry_task,
    review_work_order,
    skip_task,
    start_work_order,
    unassign_work_order,
    update_work_order,
)
from app.security.rbac import Permission, Principal

router = APIRouter(prefix="/warehouses/{warehouse_id}", tags=["work"])


@router.get("/work-orders", response_model=Page[WorkOrderRead])
async def list_work_orders_endpoint(
    warehouse_id: int,
    work_type: str | None = Query(None),
    wo_status: str | None = Query(None, alias="status"),
    assigned_to: int | None = Query(None),
    priority: int | None = Query(None),
    overdue_only: bool = Query(False),
    receipt_id: int | None = Query(None),
    sales_order_id: int | None = Query(None),
    shipment_id: int | None = Query(None),
    return_order_id: int | None = Query(None),
    cycle_count_id: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.WORK_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[WorkOrderRead]:
    return await list_work_orders(
        db,
        warehouse_id,
        params,
        work_type=work_type,
        status=wo_status,
        assigned_to=assigned_to,
        priority=priority,
        overdue_only=overdue_only,
        receipt_id=receipt_id,
        sales_order_id=sales_order_id,
        shipment_id=shipment_id,
        return_order_id=return_order_id,
        cycle_count_id=cycle_count_id,
    )


@router.get("/work-orders/my-work", response_model=Page[WorkOrderRead])
async def list_my_work_endpoint(
    warehouse_id: int,
    params: PageParams = Depends(),
    principal: Principal = require_warehouse_permission(Permission.WORK_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> Page[WorkOrderRead]:
    return await list_my_work(db, warehouse_id, principal.id, params)


@router.get("/work-orders/workload", response_model=list[UserWorkloadRead])
async def get_workload_endpoint(
    warehouse_id: int,
    _principal: Principal = require_warehouse_permission(Permission.WORK_READ),
    db: AsyncSession = Depends(get_db),
) -> list[UserWorkloadRead]:
    return await get_workload(db, warehouse_id)


@router.post(
    "/work-orders/move",
    response_model=WorkOrderDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_move_work_order_endpoint(
    warehouse_id: int,
    body: MoveWorkOrderCreate,
    principal: Principal = require_warehouse_permission(Permission.INVENTORY_MOVE),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await create_move_work_order(db, warehouse_id, body, principal.id)


@router.post("/work-orders/claim", response_model=WorkOrderDetailRead)
async def claim_work_order_endpoint(
    warehouse_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await claim_next_work_order(db, warehouse_id, principal)


@router.get("/work-orders/{work_order_id}", response_model=WorkOrderDetailRead)
async def get_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    _principal: Principal = require_warehouse_permission(Permission.WORK_READ),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await get_work_order_detail(db, warehouse_id, work_order_id)


@router.patch("/work-orders/{work_order_id}", response_model=WorkOrderDetailRead)
async def update_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    body: WorkOrderUpdate,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await update_work_order(db, warehouse_id, work_order_id, body, principal.id)


@router.post("/work-orders/{work_order_id}/assign", response_model=WorkOrderDetailRead)
async def assign_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    body: AssignWorkOrderRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await assign_work_order(
        db, warehouse_id, work_order_id, body.assigned_to, body.reason, principal.id
    )


@router.post("/work-orders/{work_order_id}/unassign", response_model=WorkOrderDetailRead)
async def unassign_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await unassign_work_order(db, warehouse_id, work_order_id, principal.id)


@router.post("/work-orders/{work_order_id}/start", response_model=WorkOrderDetailRead)
async def start_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await start_work_order(db, warehouse_id, work_order_id, principal.id)


@router.post("/work-orders/{work_order_id}/complete", response_model=WorkOrderDetailRead)
async def complete_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await complete_work_order(db, warehouse_id, work_order_id, principal.id)


@router.post("/work-orders/{work_order_id}/review", response_model=WorkOrderDetailRead)
async def review_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    body: ReviewWorkOrderRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_REVIEW),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await review_work_order(
        db, warehouse_id, work_order_id, body.approve, body.note, principal.id
    )


@router.post("/work-orders/{work_order_id}/cancel", response_model=WorkOrderDetailRead)
async def cancel_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    body: CancelWorkOrderRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await cancel_work_order(
        db, warehouse_id, work_order_id, body.cancel_reason, principal.id
    )


@router.post("/work-orders/{work_order_id}/close-short", response_model=WorkOrderDetailRead)
async def close_short_work_order_endpoint(
    warehouse_id: int,
    work_order_id: int,
    body: CloseShortWorkOrderRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> WorkOrderDetailRead:
    return await close_short_work_order(db, warehouse_id, work_order_id, body.reason, principal.id)


@router.post("/work-tasks/{task_id}/complete", response_model=WorkTaskRead)
async def complete_task_endpoint(
    warehouse_id: int,
    task_id: int,
    body: CompleteTaskRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> WorkTaskRead:
    return await run_with_retry(
        db,
        lambda: complete_task(
            db,
            warehouse_id,
            task_id,
            body.actual_qty,
            body.actual_to_location_id,
            principal.id,
        ),
    )


@router.post("/work-tasks/{task_id}/skip", response_model=WorkTaskRead)
async def skip_task_endpoint(
    warehouse_id: int,
    task_id: int,
    body: SkipTaskRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> WorkTaskRead:
    return await skip_task(db, warehouse_id, task_id, body.skip_reason, principal.id)


@router.post("/work-tasks/{task_id}/retry", response_model=WorkTaskRead)
async def retry_task_endpoint(
    warehouse_id: int,
    task_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> WorkTaskRead:
    return await retry_task(db, warehouse_id, task_id, principal.id)


@router.post("/work-tasks/{task_id}/cancel", response_model=WorkTaskRead)
async def cancel_task_endpoint(
    warehouse_id: int,
    task_id: int,
    principal: Principal = require_warehouse_permission(Permission.WORK_ASSIGN),
    db: AsyncSession = Depends(get_db),
) -> WorkTaskRead:
    return await cancel_task(db, warehouse_id, task_id, principal.id)


@router.get("/exceptions", response_model=Page[OperationExceptionRead])
async def list_exceptions_endpoint(
    warehouse_id: int,
    exc_status: str | None = Query(None, alias="status"),
    exception_type: str | None = Query(None),
    work_order_id: int | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.WORK_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[OperationExceptionRead]:
    return await list_exceptions(
        db,
        warehouse_id,
        params,
        status=exc_status,
        exception_type=exception_type,
        work_order_id=work_order_id,
    )


@router.post(
    "/exceptions",
    response_model=OperationExceptionRead,
    status_code=status.HTTP_201_CREATED,
)
async def report_exception_endpoint(
    warehouse_id: int,
    body: ExceptionCreate,
    principal: Principal = require_warehouse_permission(Permission.WORK_EXECUTE),
    db: AsyncSession = Depends(get_db),
) -> OperationExceptionRead:
    return await report_exception(db, warehouse_id, body, principal.id)


@router.get("/exceptions/{exception_id}", response_model=OperationExceptionRead)
async def get_exception_endpoint(
    warehouse_id: int,
    exception_id: int,
    _principal: Principal = require_warehouse_permission(Permission.WORK_READ),
    db: AsyncSession = Depends(get_db),
) -> OperationExceptionRead:
    exc = await get_exception(db, warehouse_id, exception_id)
    return OperationExceptionRead.model_validate(exc)


@router.post("/exceptions/{exception_id}/resolve", response_model=OperationExceptionRead)
async def resolve_exception_endpoint(
    warehouse_id: int,
    exception_id: int,
    body: ResolveExceptionRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_REVIEW),
    db: AsyncSession = Depends(get_db),
) -> OperationExceptionRead:
    return await resolve_exception(db, warehouse_id, exception_id, body, principal.id)


@router.post("/exceptions/{exception_id}/dismiss", response_model=OperationExceptionRead)
async def dismiss_exception_endpoint(
    warehouse_id: int,
    exception_id: int,
    body: DismissExceptionRequest,
    principal: Principal = require_warehouse_permission(Permission.WORK_REVIEW),
    db: AsyncSession = Depends(get_db),
) -> OperationExceptionRead:
    return await dismiss_exception(
        db, warehouse_id, exception_id, body.resolution_note, principal.id
    )
