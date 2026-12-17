from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

InsightType = Literal[
    "STOCKOUT_RISK",
    "REORDER_SUGGESTION",
    "SLOTTING_OPTIMIZATION",
    "SHRINKAGE_ANOMALY",
    "PICK_EXCEPTION_HOTSPOT",
    "SUPPLIER_QC_RISK",
    "SLA_BREACH_RISK",
    "PREDICTIVE_MAINTENANCE",
]
SeverityLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
InsightStatus = Literal["OPEN", "ACKNOWLEDGED", "APPLIED", "DISMISSED", "EXPIRED"]
AnomalyDomain = Literal["INVENTORY", "PICKING", "SUPPLIER_QC", "MAINTENANCE"]


# ── Demand Forecasting & Replenishment ────────────────────────────────────────


class DemandForecastItem(BaseModel):
    product_id: int
    sku: str
    product_name: str
    available_qty: Decimal
    inbound_open_po_qty: Decimal
    avg_daily_demand: Decimal
    demand_stddev: Decimal
    trend_pct: float
    forecast_qty: Decimal
    safety_stock_qty: Decimal
    days_of_supply: float | None
    projected_stockout_date: date | None
    suggested_reorder_qty: Decimal
    risk_level: SeverityLevel
    confidence_score: float
    method: str


class ReplenishmentRecommendRequest(BaseModel):
    lookback_days: int = Field(60, ge=14, le=365)
    target_cover_days: int = Field(7, ge=1, le=60)
    min_cover_days: int = Field(2, ge=1, le=30)
    location_ids: list[int] | None = None


class ReplenishmentRuleRecommendation(BaseModel):
    location_id: int
    location_code: str
    product_id: int
    sku: str
    current_min_qty: Decimal | None
    current_target_qty: Decimal | None
    recommended_min_qty: Decimal
    recommended_target_qty: Decimal
    avg_daily_pick_qty: Decimal
    reason: str


# ── Smart Putaway & Slotting ──────────────────────────────────────────────────


class PutawayRecommendRequest(BaseModel):
    product_id: int = Field(..., ge=1)
    lot_id: int | None = Field(None, ge=1)
    qty: Decimal = Field(..., gt=0)
    source_location_id: int | None = Field(None, ge=1)
    top_k: int = Field(5, ge=1, le=20)


class PutawayRecommendationItem(BaseModel):
    location_id: int
    location_code: str
    location_type: str
    pick_sequence: int | None
    score: float
    available_capacity: Decimal | None
    same_sku_present: bool
    reasons: list[str]


class PutawayRecommendResponse(BaseModel):
    product_id: int
    abc_class: Literal["A", "B", "C"]
    recommendations: list[PutawayRecommendationItem]


class SlottingAnalyzeRequest(BaseModel):
    lookback_days: int = Field(60, ge=7, le=365)
    max_proposals: int = Field(25, ge=1, le=100)
    persist_insights: bool = True


class SlottingProposal(BaseModel):
    product_id: int
    sku: str
    abc_class: Literal["A", "B", "C"]
    xyz_class: Literal["X", "Y", "Z"]
    from_location_id: int
    from_location_code: str
    from_pick_sequence: int | None
    to_location_id: int
    to_location_code: str
    to_pick_sequence: int | None
    qty_to_move: Decimal
    estimated_pick_distance_saving_pct: float
    insight_id: int | None = None


class SlottingAnalyzeResponse(BaseModel):
    abc_summary: dict[str, int]
    misplaced_count: int
    proposals: list[SlottingProposal]


# ── Anomaly Detection & Insights ──────────────────────────────────────────────


class AnomalyScanRequest(BaseModel):
    domains: list[AnomalyDomain] = Field(
        default_factory=lambda: ["INVENTORY", "PICKING", "SUPPLIER_QC", "MAINTENANCE"]
    )
    lookback_days: int = Field(30, ge=7, le=180)
    z_threshold: float = Field(2.5, ge=1.5, le=6.0)


class AIInsightRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    insight_type: str
    severity: str
    status: str
    title: str
    summary: str
    confidence_score: Decimal
    entity_type: str | None
    entity_id: int | None
    payload: dict[str, Any]
    dedupe_key: str
    expires_at: datetime | None
    acknowledged_by: int | None
    acknowledged_at: datetime | None
    resolved_by: int | None
    resolved_at: datetime | None
    resolution_note: str | None
    applied_entity_type: str | None
    applied_entity_id: int | None
    created_at: datetime
    updated_at: datetime


class AnomalyScanResponse(BaseModel):
    scanned_domains: list[AnomalyDomain]
    created_count: int
    updated_count: int
    insights: list[AIInsightRead]


class InsightDismissRequest(BaseModel):
    resolution_note: str = Field(..., min_length=3, max_length=1000)


class InsightApplyRequest(BaseModel):
    action: (
        Literal[
            "CREATE_SPOT_COUNT",
            "CREATE_MOVE_WORK_ORDER",
            "CREATE_DRAFT_PO",
            "CREATE_MAINTENANCE_ORDER",
        ]
        | None
    ) = None
    supplier_id: int | None = Field(None, ge=1)
    qty: Decimal | None = Field(None, gt=0)
    note: str | None = Field(None, max_length=500)


class InsightApplyResponse(BaseModel):
    insight: AIInsightRead
    applied_entity_type: str
    applied_entity_id: int


# ── Workforce SLA & Smart Assignment ──────────────────────────────────────────


class WorkSlaRiskItem(BaseModel):
    work_order_id: int
    code: str
    work_type: str
    status: str
    priority: int
    due_at: datetime
    pending_tasks: int
    estimated_minutes_remaining: float
    predicted_completion_at: datetime
    breach_probability: float
    risk_level: SeverityLevel
    recommended_action: Literal["ESCALATE_PRIORITY", "REASSIGN", "SPLIT_HELP", "ON_TRACK"]


class AssigneeRecommendation(BaseModel):
    user_id: int
    full_name: str
    score: float
    active_orders: int
    pending_tasks: int
    completed_tasks_30d: int
    reasons: list[str]


# ── Operational AI Copilot ────────────────────────────────────────────────────


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=120)


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    user_id: int
    title: str
    status: str
    created_at: datetime
    updated_at: datetime


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int
    conversation_id: int
    role: str
    content: str
    tool_calls: list[dict[str, Any]] | None
    citations: list[dict[str, Any]] | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int | None
    created_at: datetime


class CopilotSendMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)
    stream: bool = False


class CopilotSendMessageResponse(BaseModel):
    user_message: MessageRead
    assistant_message: MessageRead
    fallback_mode: bool = False


# ── Summaries & Root Cause ────────────────────────────────────────────────────


class ExceptionAnalyzeResponse(BaseModel):
    exception_id: int
    exception_code: str
    exception_type: str
    root_cause_hypotheses: list[str]
    suggested_resolution_type: str
    draft_resolution_note: str
    similar_past_exceptions: list[dict[str, Any]]
    confidence_score: float
    fallback_mode: bool = False


class ShiftHandoverRequest(BaseModel):
    from_at: datetime
    to_at: datetime


class ShiftHandoverResponse(BaseModel):
    warehouse_id: int
    from_at: datetime
    to_at: datetime
    metrics: dict[str, Any]
    top_risks: list[str]
    narrative_summary: str
    fallback_mode: bool = False


# ── Vision / OCR ──────────────────────────────────────────────────────────────


class ExtractedDocLine(BaseModel):
    raw_sku: str | None = None
    raw_barcode: str | None = None
    description: str | None = None
    qty: Decimal
    lot_number: str | None = None
    expiry_date: date | None = None
    matched_product_id: int | None = None
    matched_sku: str | None = None
    po_ordered_qty: Decimal | None = None
    po_remaining_qty: Decimal | None = None
    variance_vs_po: Decimal | None = None


class ReceivingDocExtractResponse(BaseModel):
    supplier_name: str | None = None
    document_number: str | None = None
    purchase_order_id: int | None = None
    lines: list[ExtractedDocLine]
    warnings: list[str]
    model: str


class DamageAssessResponse(BaseModel):
    damage_severity: Literal["MINOR", "MODERATE", "SEVERE"]
    suggested_disposition: Literal["QC_HOLD", "QUARANTINE", "SCRAP"]
    draft_description: str
    confidence_score: float
    model: str


# ── AI Usage / FinOps ─────────────────────────────────────────────────────────


class AIUsageFeatureBreakdown(BaseModel):
    feature: str
    calls: int
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: Decimal


class AIUsageSummaryResponse(BaseModel):
    warehouse_id: int
    total_calls: int
    error_calls: int
    total_prompt_tokens: int
    total_completion_tokens: int
    total_estimated_cost_usd: Decimal
    daily_token_budget: int
    daily_tokens_used_today: int
    daily_tokens_remaining: int
    by_feature: list[AIUsageFeatureBreakdown]
