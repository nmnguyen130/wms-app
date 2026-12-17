from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, TimestampMixin


class AIInsight(Base, TimestampMixin):
    __tablename__ = "ai_insights"
    __table_args__ = (
        CheckConstraint(
            "insight_type IN ("
            "'STOCKOUT_RISK','REORDER_SUGGESTION','SLOTTING_OPTIMIZATION',"
            "'SHRINKAGE_ANOMALY','PICK_EXCEPTION_HOTSPOT','SUPPLIER_QC_RISK',"
            "'SLA_BREACH_RISK','PREDICTIVE_MAINTENANCE')",
            name="ck_ai_insights_type",
        ),
        CheckConstraint(
            "severity IN ('LOW','MEDIUM','HIGH','CRITICAL')",
            name="ck_ai_insights_severity",
        ),
        CheckConstraint(
            "status IN ('OPEN','ACKNOWLEDGED','APPLIED','DISMISSED','EXPIRED')",
            name="ck_ai_insights_status",
        ),
        CheckConstraint(
            "confidence_score >= 0 AND confidence_score <= 1",
            name="ck_ai_insights_confidence",
        ),
        Index(
            "uq_ai_insights_open_dedupe",
            "warehouse_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("status IN ('OPEN','ACKNOWLEDGED')"),
        ),
        Index(
            "ix_ai_insights_wh_status_sev",
            "warehouse_id",
            "status",
            "severity",
            "created_at",
        ),
        Index("ix_ai_insights_wh_type_status", "warehouse_id", "insight_type", "status"),
        Index(
            "ix_ai_insights_entity",
            "entity_type",
            "entity_id",
            postgresql_where=text("entity_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    insight_type: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'OPEN'"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    dedupe_key: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_entity_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class AIConversation(Base, TimestampMixin):
    __tablename__ = "ai_conversations"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_ai_conversations_wh_id"),
        CheckConstraint("status IN ('ACTIVE','ARCHIVED')", name="ck_ai_conversations_status"),
        Index("ix_ai_conversations_wh_user", "warehouse_id", "user_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'ACTIVE'"))


class AIMessage(Base, CreatedAtMixin):
    __tablename__ = "ai_messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["warehouse_id", "conversation_id"],
            ["ai_conversations.warehouse_id", "ai_conversations.id"],
            ondelete="CASCADE",
            name="fk_ai_messages_conversation",
        ),
        CheckConstraint("role IN ('USER','ASSISTANT','TOOL')", name="ck_ai_messages_role"),
        CheckConstraint(
            "prompt_tokens IS NULL OR prompt_tokens >= 0", name="ck_ai_messages_prompt_tokens"
        ),
        CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name="ck_ai_messages_completion_tokens",
        ),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="ck_ai_messages_latency"),
        Index("ix_ai_messages_conv_id", "conversation_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    conversation_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_calls: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    citations: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AIUsageLog(Base, CreatedAtMixin):
    __tablename__ = "ai_usage_logs"
    __table_args__ = (
        CheckConstraint(
            "feature IN ('COPILOT','EXCEPTION_SUMMARY','SHIFT_HANDOVER',"
            "'DOCUMENT_OCR','DAMAGE_VISION','FORECAST_EXPLAIN')",
            name="ck_ai_usage_logs_feature",
        ),
        CheckConstraint(
            "status IN ('SUCCESS','ERROR','TIMEOUT','BUDGET_EXCEEDED','RATE_LIMITED')",
            name="ck_ai_usage_logs_status",
        ),
        CheckConstraint("prompt_tokens >= 0", name="ck_ai_usage_logs_prompt_tokens"),
        CheckConstraint("completion_tokens >= 0", name="ck_ai_usage_logs_completion_tokens"),
        CheckConstraint("estimated_cost_usd >= 0", name="ck_ai_usage_logs_cost"),
        CheckConstraint("latency_ms >= 0", name="ck_ai_usage_logs_latency"),
        Index("ix_ai_usage_logs_wh_created", "warehouse_id", "created_at"),
        Index("ix_ai_usage_logs_actor_created", "actor_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    actor_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    feature: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    completion_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    estimated_cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
