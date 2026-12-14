from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, Qty, TimestampMixin


class WorkOrder(Base, TimestampMixin):
    __tablename__ = "work_orders"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_work_orders_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_work_orders_wh_code"),
        ForeignKeyConstraint(
            ["warehouse_id", "receipt_id"],
            ["receipts.warehouse_id", "receipts.id"],
            ondelete="RESTRICT",
            name="fk_work_orders_receipt",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "sales_order_id"],
            ["sales_orders.warehouse_id", "sales_orders.id"],
            ondelete="RESTRICT",
            name="fk_work_orders_sales_order",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "shipment_id"],
            ["shipments.warehouse_id", "shipments.id"],
            ondelete="RESTRICT",
            name="fk_work_orders_shipment",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "return_order_id"],
            ["return_orders.warehouse_id", "return_orders.id"],
            ondelete="RESTRICT",
            name="fk_work_orders_return_order",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "cycle_count_id"],
            ["cycle_counts.warehouse_id", "cycle_counts.id"],
            ondelete="RESTRICT",
            name="fk_work_orders_cycle_count",
        ),
        CheckConstraint(
            "work_type IN ('RECEIVE','QC','PUTAWAY','PICK','PACK',"
            "'DISPATCH','MOVE','REPLENISH','COUNT')",
            name="ck_work_orders_type",
        ),
        CheckConstraint(
            "status IN ('OPEN','ASSIGNED','IN_PROGRESS','PENDING_REVIEW','COMPLETED','CANCELLED')",
            name="ck_work_orders_status",
        ),
        CheckConstraint("priority BETWEEN 1 AND 10", name="ck_work_orders_priority"),
        CheckConstraint(
            "num_nonnulls(receipt_id, sales_order_id, shipment_id, "
            "return_order_id, cycle_count_id) "
            "= CASE WHEN work_type IN ('MOVE','REPLENISH') THEN 0 ELSE 1 END",
            name="ck_work_orders_doc_count",
        ),
        CheckConstraint(
            "CASE work_type "
            "WHEN 'RECEIVE' THEN receipt_id IS NOT NULL OR return_order_id IS NOT NULL "
            "WHEN 'QC' THEN receipt_id IS NOT NULL "
            "WHEN 'PUTAWAY' THEN receipt_id IS NOT NULL OR return_order_id IS NOT NULL "
            "WHEN 'PICK' THEN sales_order_id IS NOT NULL OR return_order_id IS NOT NULL "
            "WHEN 'PACK' THEN sales_order_id IS NOT NULL "
            "WHEN 'DISPATCH' THEN shipment_id IS NOT NULL OR return_order_id IS NOT NULL "
            "WHEN 'COUNT' THEN cycle_count_id IS NOT NULL "
            "ELSE true END",
            name="ck_work_orders_doc_type",
        ),
        CheckConstraint(
            "status <> 'OPEN' OR assigned_to IS NULL", name="ck_work_orders_open_unassigned"
        ),
        CheckConstraint(
            "status NOT IN ('ASSIGNED','IN_PROGRESS') OR "
            "(assigned_to IS NOT NULL AND assigned_by IS NOT NULL AND assigned_at IS NOT NULL)",
            name="ck_work_orders_assigned_fields",
        ),
        CheckConstraint(
            "status <> 'IN_PROGRESS' OR started_at IS NOT NULL", name="ck_work_orders_started"
        ),
        CheckConstraint(
            "status NOT IN ('PENDING_REVIEW','COMPLETED') OR "
            "(completed_by IS NOT NULL AND completed_at IS NOT NULL)",
            name="ck_work_orders_completed_fields",
        ),
        CheckConstraint(
            "status <> 'CANCELLED' OR (cancelled_at IS NOT NULL AND cancel_reason IS NOT NULL)",
            name="ck_work_orders_cancelled_fields",
        ),
        CheckConstraint(
            "reviewed_by IS NULL OR completed_by IS NULL OR reviewed_by <> completed_by",
            name="ck_work_orders_sod",
        ),
        CheckConstraint(
            "status <> 'PENDING_REVIEW' OR requires_review", name="ck_work_orders_pending_review"
        ),
        CheckConstraint(
            "NOT requires_review OR status <> 'COMPLETED' OR "
            "(reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="ck_work_orders_reviewed_fields",
        ),
        Index(
            "ix_work_orders_active",
            "warehouse_id",
            "status",
            "priority",
            "due_at",
            postgresql_where="status IN ('OPEN','ASSIGNED','IN_PROGRESS','PENDING_REVIEW')",
        ),
        Index(
            "ix_work_orders_open_queue",
            "warehouse_id",
            "priority",
            "due_at",
            "id",
            postgresql_where="status = 'OPEN'",
        ),
        Index(
            "ix_work_orders_assignee",
            "assigned_to",
            "status",
            postgresql_where="status IN ('ASSIGNED','IN_PROGRESS')",
        ),
        Index("ix_work_orders_wh_type_status", "warehouse_id", "work_type", "status"),
        Index("ix_work_orders_completed_by", "completed_by", "completed_at"),
        Index("ix_work_orders_receipt_id", "receipt_id", postgresql_where="receipt_id IS NOT NULL"),
        Index(
            "ix_work_orders_so_id", "sales_order_id", postgresql_where="sales_order_id IS NOT NULL"
        ),
        Index(
            "ix_work_orders_shipment_id", "shipment_id", postgresql_where="shipment_id IS NOT NULL"
        ),
        Index(
            "ix_work_orders_return_order_id",
            "return_order_id",
            postgresql_where="return_order_id IS NOT NULL",
        ),
        Index(
            "ix_work_orders_cycle_count_id",
            "cycle_count_id",
            postgresql_where="cycle_count_id IS NOT NULL",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    work_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="OPEN")
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="5")
    receipt_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sales_order_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    return_order_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cycle_count_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    requires_review: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_to: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    assigned_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    completed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class WorkTask(Base, CreatedAtMixin):
    __tablename__ = "work_tasks"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_work_tasks_wh_id"),
        UniqueConstraint("work_order_id", "line_no", name="uq_work_tasks_order_line"),
        ForeignKeyConstraint(
            ["warehouse_id", "work_order_id"],
            ["work_orders.warehouse_id", "work_orders.id"],
            ondelete="RESTRICT",
            name="fk_work_tasks_order",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "source_balance_id"],
            ["stock_balances.warehouse_id", "stock_balances.id"],
            ondelete="RESTRICT",
            name="fk_work_tasks_balance",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "to_location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_work_tasks_to_loc",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "actual_to_location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_work_tasks_actual_to_loc",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "receipt_line_id"],
            ["receipt_lines.warehouse_id", "receipt_lines.id"],
            ondelete="RESTRICT",
            name="fk_work_tasks_receipt_line",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "sales_order_line_id"],
            ["sales_order_lines.warehouse_id", "sales_order_lines.id"],
            ondelete="RESTRICT",
            name="fk_work_tasks_so_line",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "return_line_id"],
            ["return_order_lines.warehouse_id", "return_order_lines.id"],
            ondelete="RESTRICT",
            name="fk_work_tasks_return_line",
        ),
        CheckConstraint("line_no >= 1", name="ck_work_tasks_line_no"),
        CheckConstraint("expected_qty > 0", name="ck_work_tasks_expected_qty"),
        CheckConstraint("actual_qty IS NULL OR actual_qty >= 0", name="ck_work_tasks_actual_qty"),
        CheckConstraint(
            "status IN ('PENDING','COMPLETED','SKIPPED','CANCELLED')",
            name="ck_work_tasks_status",
        ),
        CheckConstraint(
            "num_nonnulls(receipt_line_id, sales_order_line_id, return_line_id) <= 1",
            name="ck_work_tasks_doc_line",
        ),
        CheckConstraint(
            "actual_qty IS NULL OR actual_qty <= expected_qty",
            name="ck_work_tasks_actual_le_expected",
        ),
        CheckConstraint(
            "status = 'COMPLETED' OR actual_qty IS NULL",
            name="ck_work_tasks_actual_only_completed",
        ),
        CheckConstraint(
            "status <> 'COMPLETED' OR (actual_qty IS NOT NULL "
            "AND actual_to_location_id IS NOT NULL "
            "AND executed_by IS NOT NULL AND executed_at IS NOT NULL)",
            name="ck_work_tasks_completed_fields",
        ),
        CheckConstraint(
            "status <> 'SKIPPED' OR (skip_reason IS NOT NULL AND executed_by IS NOT NULL "
            "AND executed_at IS NOT NULL)",
            name="ck_work_tasks_skipped_fields",
        ),
        Index("ix_work_tasks_executed", "executed_by", "executed_at"),
        Index(
            "ix_work_tasks_open_balance",
            "source_balance_id",
            postgresql_where="status IN ('PENDING','SKIPPED')",
        ),
        Index(
            "ix_work_tasks_so_line",
            "sales_order_line_id",
            postgresql_where="sales_order_line_id IS NOT NULL",
        ),
        Index(
            "ix_work_tasks_receipt_line",
            "receipt_line_id",
            postgresql_where="receipt_line_id IS NOT NULL",
        ),
        Index(
            "ix_work_tasks_return_line",
            "return_line_id",
            postgresql_where="return_line_id IS NOT NULL",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    work_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    source_balance_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    to_location_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expected_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    actual_qty: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    actual_to_location_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="PENDING")
    executed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    receipt_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sales_order_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    return_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class OperationException(Base, TimestampMixin):
    __tablename__ = "operation_exceptions"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "code", name="uq_op_exceptions_wh_code"),
        ForeignKeyConstraint(
            ["warehouse_id", "work_order_id"],
            ["work_orders.warehouse_id", "work_orders.id"],
            ondelete="RESTRICT",
            name="fk_op_exceptions_wo",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "work_task_id"],
            ["work_tasks.warehouse_id", "work_tasks.id"],
            ondelete="RESTRICT",
            name="fk_op_exceptions_task",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "receipt_line_id"],
            ["receipt_lines.warehouse_id", "receipt_lines.id"],
            ondelete="RESTRICT",
            name="fk_op_exceptions_receipt_line",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "shipment_id"],
            ["shipments.warehouse_id", "shipments.id"],
            ondelete="RESTRICT",
            name="fk_op_exceptions_shipment",
        ),
        ForeignKeyConstraint(
            ["product_id", "lot_id"],
            ["lots.product_id", "lots.id"],
            ondelete="RESTRICT",
            name="fk_op_exceptions_lot",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_op_exceptions_location",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "adjustment_id"],
            ["inventory_adjustments.warehouse_id", "inventory_adjustments.id"],
            ondelete="RESTRICT",
            name="fk_op_exceptions_adjustment",
        ),
        CheckConstraint(
            "exception_type IN ('SHORT_RECEIPT','OVER_RECEIPT','WRONG_ITEM','DAMAGED_GOODS',"
            "'QC_FAILED','SHORT_PICK','LOCATION_EMPTY','COUNT_VARIANCE',"
            "'MISSING_INVENTORY','DELIVERY_FAILED','OTHER')",
            name="ck_op_exceptions_type",
        ),
        CheckConstraint(
            "status IN ('OPEN','RESOLVED','DISMISSED')",
            name="ck_op_exceptions_status",
        ),
        CheckConstraint(
            "resolution_type IS NULL OR resolution_type IN ('RECOUNT','REALLOCATE','BACKORDER',"
            "'ADJUSTMENT','SUPPLIER_RETURN','SCRAP','REDISPATCH','NO_ACTION','OTHER')",
            name="ck_op_exceptions_resolution_type",
        ),
        CheckConstraint(
            "status = 'OPEN' OR (resolved_by IS NOT NULL AND resolved_at IS NOT NULL "
            "AND resolution_note IS NOT NULL)",
            name="ck_op_exceptions_resolved_fields",
        ),
        CheckConstraint(
            "status <> 'RESOLVED' OR resolution_type IS NOT NULL",
            name="ck_op_exceptions_resolved_type",
        ),
        Index("ix_op_exceptions_wh_status", "warehouse_id", "status", "reported_at"),
        Index("ix_op_exceptions_task", "work_task_id", postgresql_where="work_task_id IS NOT NULL"),
        Index("ix_op_exceptions_wo", "work_order_id", postgresql_where="work_order_id IS NOT NULL"),
        Index(
            "ix_op_exceptions_receipt_line",
            "receipt_line_id",
            postgresql_where="receipt_line_id IS NOT NULL",
        ),
        Index(
            "ix_op_exceptions_shipment", "shipment_id", postgresql_where="shipment_id IS NOT NULL"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    exception_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="OPEN")
    work_order_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    work_task_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    receipt_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    shipment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    product_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=True
    )
    lot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    location_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expected_qty: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    actual_qty: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    reported_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    resolution_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    adjustment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
