from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_warehouse_permission
from app.core.database import get_db
from app.core.pagination import Page, PageParams
from app.modules.ai.schemas import (
    AIInsightRead,
    AIUsageSummaryResponse,
    AnomalyScanRequest,
    AnomalyScanResponse,
    AssigneeRecommendation,
    ConversationCreateRequest,
    ConversationRead,
    CopilotSendMessageRequest,
    CopilotSendMessageResponse,
    DamageAssessResponse,
    DemandForecastItem,
    ExceptionAnalyzeResponse,
    InsightApplyRequest,
    InsightApplyResponse,
    InsightDismissRequest,
    MessageRead,
    PutawayRecommendRequest,
    PutawayRecommendResponse,
    ReceivingDocExtractResponse,
    ReplenishmentRecommendRequest,
    ReplenishmentRuleRecommendation,
    SeverityLevel,
    ShiftHandoverRequest,
    ShiftHandoverResponse,
    SlottingAnalyzeRequest,
    SlottingAnalyzeResponse,
    WorkSlaRiskItem,
)
from app.modules.ai.services import (
    acknowledge_insight,
    analyze_exception,
    analyze_slotting,
    apply_insight,
    archive_conversation,
    assess_damage,
    create_conversation,
    dismiss_insight,
    extract_receiving_doc,
    generate_shift_handover,
    get_ai_usage_summary,
    get_demand_forecasts,
    get_insight,
    get_replenishment_recommendations,
    get_work_sla_risks,
    list_conversations,
    list_insights,
    list_messages,
    recommend_putaway_bins,
    recommend_work_order_assignee,
    scan_anomalies,
    send_message,
    stream_copilot_events,
)
from app.security.rbac import Permission, Principal, enforce_warehouse_permission

router = APIRouter(prefix="/warehouses/{warehouse_id}/ai", tags=["ai"])


# ── Pillar A: Demand Forecasting & Replenishment ──────────────────────────────


@router.get("/forecasts/demand", response_model=Page[DemandForecastItem])
async def demand_forecasts_endpoint(
    warehouse_id: int,
    horizon_days: int = Query(30, ge=7, le=90),
    lookback_days: int = Query(90, ge=14, le=365),
    product_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    only_at_risk: bool = Query(False),
    service_level: float = Query(0.95, ge=0.80, le=0.99),
    force_refresh: bool = Query(False),
    params: PageParams = Depends(),
    principal: Principal = require_warehouse_permission(Permission.AI_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[DemandForecastItem]:
    enforce_warehouse_permission(principal, warehouse_id, Permission.INVENTORY_READ)
    return await get_demand_forecasts(
        db,
        warehouse_id,
        params,
        horizon_days=horizon_days,
        lookback_days=lookback_days,
        product_id=product_id,
        category_id=category_id,
        only_at_risk=only_at_risk,
        service_level=service_level,
        force_refresh=force_refresh,
    )


@router.post(
    "/forecasts/replenishment-recommendations",
    response_model=list[ReplenishmentRuleRecommendation],
)
async def replenishment_recommendations_endpoint(
    warehouse_id: int,
    body: ReplenishmentRecommendRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_MANAGE),
    db: AsyncSession = Depends(get_db),
) -> list[ReplenishmentRuleRecommendation]:
    enforce_warehouse_permission(principal, warehouse_id, Permission.INVENTORY_READ)
    return await get_replenishment_recommendations(db, warehouse_id, body)


# ── Pillar A: Smart Putaway & Slotting ────────────────────────────────────────


@router.post("/putaway/recommend", response_model=PutawayRecommendResponse)
async def putaway_recommend_endpoint(
    warehouse_id: int,
    body: PutawayRecommendRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_READ),
    db: AsyncSession = Depends(get_db),
) -> PutawayRecommendResponse:
    enforce_warehouse_permission(principal, warehouse_id, Permission.INVENTORY_READ)
    return await recommend_putaway_bins(db, warehouse_id, body)


@router.post("/slotting/analyze", response_model=SlottingAnalyzeResponse)
async def slotting_analyze_endpoint(
    warehouse_id: int,
    body: SlottingAnalyzeRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_MANAGE),
    db: AsyncSession = Depends(get_db),
) -> SlottingAnalyzeResponse:
    enforce_warehouse_permission(principal, warehouse_id, Permission.INVENTORY_READ)
    return await analyze_slotting(db, warehouse_id, principal.id, body)


# ── Pillar A: Anomaly Detection & Insights Workflow ───────────────────────────


@router.post("/anomalies/scan", response_model=AnomalyScanResponse)
async def anomalies_scan_endpoint(
    warehouse_id: int,
    body: AnomalyScanRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_MANAGE),
    db: AsyncSession = Depends(get_db),
) -> AnomalyScanResponse:
    enforce_warehouse_permission(principal, warehouse_id, Permission.INVENTORY_READ)
    return await scan_anomalies(db, warehouse_id, principal.id, body)


@router.get("/insights", response_model=Page[AIInsightRead])
async def list_insights_endpoint(
    warehouse_id: int,
    insight_type: str | None = Query(None),
    severity: str | None = Query(None),
    status: str | None = Query(None),
    entity_type: str | None = Query(None),
    params: PageParams = Depends(),
    _principal: Principal = require_warehouse_permission(Permission.AI_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[AIInsightRead]:
    return await list_insights(
        db,
        warehouse_id,
        params,
        insight_type=insight_type,
        severity=severity,
        status=status,
        entity_type=entity_type,
    )


@router.get("/insights/{insight_id}", response_model=AIInsightRead)
async def get_insight_endpoint(
    warehouse_id: int,
    insight_id: int,
    _principal: Principal = require_warehouse_permission(Permission.AI_READ),
    db: AsyncSession = Depends(get_db),
) -> AIInsightRead:
    row = await get_insight(db, warehouse_id, insight_id)
    return AIInsightRead.model_validate(row)


@router.post("/insights/{insight_id}/acknowledge", response_model=AIInsightRead)
async def acknowledge_insight_endpoint(
    warehouse_id: int,
    insight_id: int,
    principal: Principal = require_warehouse_permission(Permission.AI_MANAGE),
    db: AsyncSession = Depends(get_db),
) -> AIInsightRead:
    return await acknowledge_insight(db, warehouse_id, insight_id, principal.id)


@router.post("/insights/{insight_id}/dismiss", response_model=AIInsightRead)
async def dismiss_insight_endpoint(
    warehouse_id: int,
    insight_id: int,
    body: InsightDismissRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_MANAGE),
    db: AsyncSession = Depends(get_db),
) -> AIInsightRead:
    return await dismiss_insight(db, warehouse_id, insight_id, principal.id, body.resolution_note)


@router.post("/insights/{insight_id}/apply", response_model=InsightApplyResponse)
async def apply_insight_endpoint(
    warehouse_id: int,
    insight_id: int,
    body: InsightApplyRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_MANAGE),
    db: AsyncSession = Depends(get_db),
) -> InsightApplyResponse:
    return await apply_insight(db, warehouse_id, insight_id, principal, body)


# ── Pillar A: Workforce SLA & Smart Assignment ────────────────────────────────


@router.get("/work/sla-risk", response_model=Page[WorkSlaRiskItem])
async def work_sla_risk_endpoint(
    warehouse_id: int,
    work_type: str | None = Query(None),
    min_risk: SeverityLevel = Query("MEDIUM"),
    params: PageParams = Depends(),
    principal: Principal = require_warehouse_permission(Permission.AI_READ),
    db: AsyncSession = Depends(get_db),
) -> Page[WorkSlaRiskItem]:
    enforce_warehouse_permission(principal, warehouse_id, Permission.WORK_READ)
    return await get_work_sla_risks(
        db, warehouse_id, params, work_type=work_type, min_risk=min_risk
    )


@router.post(
    "/work-orders/{work_order_id}/recommend-assignee",
    response_model=list[AssigneeRecommendation],
)
async def recommend_assignee_endpoint(
    warehouse_id: int,
    work_order_id: int,
    principal: Principal = require_warehouse_permission(Permission.AI_READ),
    db: AsyncSession = Depends(get_db),
) -> list[AssigneeRecommendation]:
    enforce_warehouse_permission(principal, warehouse_id, Permission.WORK_ASSIGN)
    return await recommend_work_order_assignee(db, warehouse_id, work_order_id)


# ── Pillar B: Operational AI Copilot ──────────────────────────────────────────


@router.post("/copilot/conversations", response_model=ConversationRead, status_code=201)
async def create_conversation_endpoint(
    warehouse_id: int,
    body: ConversationCreateRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> ConversationRead:
    return await create_conversation(db, warehouse_id, principal.id, body)


@router.get("/copilot/conversations", response_model=Page[ConversationRead])
async def list_conversations_endpoint(
    warehouse_id: int,
    params: PageParams = Depends(),
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> Page[ConversationRead]:
    return await list_conversations(db, warehouse_id, principal.id, params)


@router.get("/copilot/conversations/{conversation_id}/messages", response_model=Page[MessageRead])
async def list_messages_endpoint(
    warehouse_id: int,
    conversation_id: int,
    params: PageParams = Depends(),
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> Page[MessageRead]:
    return await list_messages(db, warehouse_id, conversation_id, principal.id, params)


@router.post(
    "/copilot/conversations/{conversation_id}/messages",
    response_model=CopilotSendMessageResponse,
)
async def send_message_endpoint(
    warehouse_id: int,
    conversation_id: int,
    body: CopilotSendMessageRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
):
    result = await send_message(db, warehouse_id, conversation_id, principal, body.content)
    if body.stream:
        return StreamingResponse(
            stream_copilot_events(result),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store"},
        )
    return result


@router.delete("/copilot/conversations/{conversation_id}", response_model=ConversationRead)
async def archive_conversation_endpoint(
    warehouse_id: int,
    conversation_id: int,
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> ConversationRead:
    return await archive_conversation(db, warehouse_id, conversation_id, principal.id)


# ── Pillar B: Summaries & Root Cause ──────────────────────────────────────────


@router.post("/exceptions/{exception_id}/analyze", response_model=ExceptionAnalyzeResponse)
async def analyze_exception_endpoint(
    warehouse_id: int,
    exception_id: int,
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> ExceptionAnalyzeResponse:
    enforce_warehouse_permission(principal, warehouse_id, Permission.WORK_READ)
    return await analyze_exception(db, warehouse_id, exception_id, principal)


@router.post("/reports/shift-handover", response_model=ShiftHandoverResponse)
async def shift_handover_endpoint(
    warehouse_id: int,
    body: ShiftHandoverRequest,
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> ShiftHandoverResponse:
    enforce_warehouse_permission(principal, warehouse_id, Permission.WORK_READ)
    return await generate_shift_handover(db, warehouse_id, principal, body.from_at, body.to_at)


# ── Pillar B: Vision & Document OCR ───────────────────────────────────────────


@router.post("/vision/extract-receiving-doc", response_model=ReceivingDocExtractResponse)
async def extract_receiving_doc_endpoint(
    warehouse_id: int,
    file: UploadFile = File(...),
    purchase_order_id: int | None = Form(None),
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> ReceivingDocExtractResponse:
    enforce_warehouse_permission(principal, warehouse_id, Permission.INBOUND_RECEIVE)
    file_bytes = await file.read()
    return await extract_receiving_doc(
        db,
        warehouse_id,
        principal,
        file_bytes=file_bytes,
        content_type=file.content_type,
        purchase_order_id=purchase_order_id,
    )


@router.post("/vision/assess-damage", response_model=DamageAssessResponse)
async def assess_damage_endpoint(
    warehouse_id: int,
    file: UploadFile = File(...),
    note: str | None = Form(None),
    principal: Principal = require_warehouse_permission(Permission.AI_COPILOT),
    db: AsyncSession = Depends(get_db),
) -> DamageAssessResponse:
    enforce_warehouse_permission(principal, warehouse_id, Permission.WORK_EXECUTE)
    file_bytes = await file.read()
    return await assess_damage(
        db,
        warehouse_id,
        principal,
        file_bytes=file_bytes,
        content_type=file.content_type,
        note=note,
    )


# ── Observability & FinOps ────────────────────────────────────────────────────


@router.get("/usage", response_model=AIUsageSummaryResponse)
async def ai_usage_endpoint(
    warehouse_id: int,
    from_date: datetime | None = Query(None),
    to_date: datetime | None = Query(None),
    _principal: Principal = require_warehouse_permission(Permission.AI_MANAGE),
    db: AsyncSession = Depends(get_db),
) -> AIUsageSummaryResponse:
    return await get_ai_usage_summary(db, warehouse_id, from_date=from_date, to_date=to_date)
