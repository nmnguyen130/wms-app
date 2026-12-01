from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.core.database import get_db
from app.modules.ai.schemas import (
    AnomalyResponse,
    CopilotRequest,
    CopilotResponse,
    ForecastResponse,
    PickPathRequest,
    PickPathResponse,
    SlottingResponse,
)
from app.modules.ai.service import AIService
from app.modules.auth.model import User
from app.security.permissions import Permission

router = APIRouter(prefix="/ai", tags=["ai"])


@router.get("/slotting/{warehouse_id}", response_model=SlottingResponse)
async def slotting(
    warehouse_id: UUID,
    days: int = Query(default=30, ge=1, le=365),
    current_user: User = Depends(require_permission(Permission.AI_OPTIMIZE)),
    db: AsyncSession = Depends(get_db),
) -> SlottingResponse:
    return await AIService(db).slotting(current_user, warehouse_id, days=days)


@router.post("/pick-path", response_model=PickPathResponse)
async def pick_path(
    data: PickPathRequest,
    current_user: User = Depends(require_permission(Permission.AI_OPTIMIZE)),
    db: AsyncSession = Depends(get_db),
) -> PickPathResponse:
    return await AIService(db).pick_path(current_user, data)


@router.get("/anomalies/{warehouse_id}", response_model=AnomalyResponse)
async def anomalies(
    warehouse_id: UUID,
    days: int = Query(default=60, ge=1, le=365),
    z_threshold: float = Query(default=2.5, ge=1.0, le=5.0),
    current_user: User = Depends(require_permission(Permission.AI_OPTIMIZE)),
    db: AsyncSession = Depends(get_db),
) -> AnomalyResponse:
    return await AIService(db).anomalies(
        current_user, warehouse_id, days=days, z_threshold=z_threshold
    )


@router.get("/forecast/{warehouse_id}", response_model=ForecastResponse)
async def forecast(
    warehouse_id: UUID,
    horizon_days: int = Query(default=14, ge=1, le=90),
    history_days: int = Query(default=60, ge=7, le=365),
    current_user: User = Depends(require_permission(Permission.AI_OPTIMIZE)),
    db: AsyncSession = Depends(get_db),
) -> ForecastResponse:
    return await AIService(db).forecast(
        current_user, warehouse_id, horizon_days=horizon_days, history_days=history_days
    )


@router.post("/copilot", response_model=CopilotResponse)
async def copilot(
    data: CopilotRequest,
    current_user: User = Depends(require_permission(Permission.AI_OPTIMIZE)),
    db: AsyncSession = Depends(get_db),
) -> CopilotResponse:
    return await AIService(db).copilot(current_user, data)
