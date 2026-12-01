from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams, paginate
from app.modules.auth.model import User
from app.modules.inventory.schemas import (
    CycleCountCreate,
    CycleCountResponse,
    CycleCountSubmit,
    LotCreate,
    LotResponse,
    StockAdjustmentRequest,
    StockBalanceResponse,
    StockLedgerResponse,
    StockTransferRequest,
)
from app.modules.inventory.service import InventoryService
from app.security.permissions import Permission

router = APIRouter(tags=["inventory"])


def _balance_response(b) -> StockBalanceResponse:
    return StockBalanceResponse(
        id=b.id,
        warehouse_id=b.warehouse_id,
        location_id=b.location_id,
        product_id=b.product_id,
        lot_id=b.lot_id,
        on_hand_qty=b.on_hand_qty,
        reserved_qty=b.reserved_qty,
        available_qty=b.available_qty,
        status=b.status,
        version=b.version,
        last_counted_at=b.last_counted_at,
    )


@router.post("/lots", response_model=LotResponse, status_code=status.HTTP_201_CREATED)
async def create_lot(
    data: LotCreate,
    current_user: User = Depends(require_permission(Permission.INVENTORY_ADJUST)),
    db: AsyncSession = Depends(get_db),
) -> LotResponse:
    return LotResponse.model_validate(await InventoryService(db).create_lot(current_user, data))


@router.get("/lots", response_model=Page[LotResponse])
async def list_lots(
    params: PageParams = Depends(),
    product_id: UUID | None = Query(default=None),
    _: User = Depends(require_permission(Permission.INVENTORY_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[LotResponse]:
    items, total = await InventoryService(db).list_lots(params, product_id=product_id)
    return paginate([LotResponse.model_validate(x) for x in items], total, params)


@router.get("/lots/{lot_id}", response_model=LotResponse)
async def get_lot(
    lot_id: UUID,
    _: User = Depends(require_permission(Permission.INVENTORY_READ)),
    db: AsyncSession = Depends(get_db),
) -> LotResponse:
    return LotResponse.model_validate(await InventoryService(db).get_lot(lot_id))


@router.get("/balances", response_model=Page[StockBalanceResponse])
async def list_balances(
    params: PageParams = Depends(),
    warehouse_id: UUID | None = Query(default=None),
    product_id: UUID | None = Query(default=None),
    location_id: UUID | None = Query(default=None),
    current_user: User = Depends(require_permission(Permission.INVENTORY_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[StockBalanceResponse]:
    items, total = await InventoryService(db).list_balances(
        current_user, params,
        warehouse_id=warehouse_id, product_id=product_id, location_id=location_id,
    )
    return paginate([_balance_response(b) for b in items], total, params)


@router.get("/ledger", response_model=Page[StockLedgerResponse])
async def list_ledger(
    params: PageParams = Depends(),
    warehouse_id: UUID | None = Query(default=None),
    product_id: UUID | None = Query(default=None),
    current_user: User = Depends(require_permission(Permission.INVENTORY_READ)),
    db: AsyncSession = Depends(get_db),
) -> Page[StockLedgerResponse]:
    items, total = await InventoryService(db).list_ledger(
        current_user, params, warehouse_id=warehouse_id, product_id=product_id
    )
    return paginate([StockLedgerResponse.model_validate(x) for x in items], total, params)


@router.post("/transfers", response_model=list[StockLedgerResponse], status_code=status.HTTP_201_CREATED)
async def transfer_stock(
    data: StockTransferRequest,
    current_user: User = Depends(require_permission(Permission.INVENTORY_TRANSFER)),
    db: AsyncSession = Depends(get_db),
) -> list[StockLedgerResponse]:
    ledgers = await InventoryService(db).transfer(current_user, data)
    return [StockLedgerResponse.model_validate(x) for x in ledgers]


@router.post("/adjustments", response_model=StockLedgerResponse, status_code=status.HTTP_201_CREATED)
async def adjust_stock(
    data: StockAdjustmentRequest,
    current_user: User = Depends(require_permission(Permission.INVENTORY_ADJUST)),
    db: AsyncSession = Depends(get_db),
) -> StockLedgerResponse:
    return StockLedgerResponse.model_validate(
        await InventoryService(db).adjust(current_user, data)
    )


@router.post("/cycle-counts", response_model=CycleCountResponse, status_code=status.HTTP_201_CREATED)
async def create_cycle_count(
    data: CycleCountCreate,
    current_user: User = Depends(require_permission(Permission.CYCLE_COUNT_EXECUTE)),
    db: AsyncSession = Depends(get_db),
) -> CycleCountResponse:
    return CycleCountResponse.model_validate(
        await InventoryService(db).create_cycle_count(current_user, data)
    )


@router.get("/cycle-counts/{count_id}", response_model=CycleCountResponse)
async def get_cycle_count(
    count_id: UUID,
    current_user: User = Depends(require_permission(Permission.INVENTORY_READ)),
    db: AsyncSession = Depends(get_db),
) -> CycleCountResponse:
    return CycleCountResponse.model_validate(
        await InventoryService(db).get_cycle_count(current_user, count_id)
    )


@router.post("/cycle-counts/{count_id}/submit", response_model=CycleCountResponse)
async def submit_cycle_count(
    count_id: UUID,
    data: CycleCountSubmit,
    current_user: User = Depends(require_permission(Permission.CYCLE_COUNT_EXECUTE)),
    db: AsyncSession = Depends(get_db),
) -> CycleCountResponse:
    return CycleCountResponse.model_validate(
        await InventoryService(db).submit_cycle_count(current_user, count_id, data)
    )


@router.post("/cycle-counts/{count_id}/approve", response_model=CycleCountResponse)
async def approve_cycle_count(
    count_id: UUID,
    current_user: User = Depends(require_permission(Permission.CYCLE_COUNT_APPROVE)),
    db: AsyncSession = Depends(get_db),
) -> CycleCountResponse:
    return CycleCountResponse.model_validate(
        await InventoryService(db).approve_cycle_count(current_user, count_id)
    )
