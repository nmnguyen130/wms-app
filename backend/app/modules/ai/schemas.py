from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class SlottingItem(BaseModel):
    product_id: UUID
    sku: str
    name: str
    pick_count: int
    total_qty: Decimal
    velocity_class: str  # A / B / C
    recommended_zone: str


class SlottingResponse(BaseModel):
    warehouse_id: UUID
    days: int
    class_a: int
    class_b: int
    class_c: int
    items: list[SlottingItem]


class LocationPoint(BaseModel):
    location_id: UUID
    location_code: str
    x: float
    y: float


class PickPathRequest(BaseModel):
    warehouse_id: UUID
    locations: list[LocationPoint] = Field(min_length=1)
    start_x: float = 0.0
    start_y: float = 0.0


class PickPathResponse(BaseModel):
    warehouse_id: UUID
    original_distance: float
    optimized_distance: float
    savings_pct: float
    path: list[LocationPoint]


class AnomalyItem(BaseModel):
    product_id: UUID
    sku: str
    movement_type: str
    qty_change: Decimal
    z_score: float
    risk: str
    reason: str


class AnomalyResponse(BaseModel):
    warehouse_id: UUID
    analyzed: int
    anomalies: list[AnomalyItem]


class ForecastItem(BaseModel):
    product_id: UUID
    sku: str
    name: str
    daily_avg: float
    forecast_daily: float
    reorder_point: float
    trend: str


class ForecastResponse(BaseModel):
    warehouse_id: UUID
    horizon_days: int
    items: list[ForecastItem]


class CopilotRequest(BaseModel):
    warehouse_id: UUID
    prompt: str = Field(min_length=2, max_length=500)


class CopilotResponse(BaseModel):
    warehouse_id: UUID
    query: str
    intent: str
    summary: str
    insights: list[str]
    actions: list[str]
