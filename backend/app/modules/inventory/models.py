from datetime import datetime
from decimal import Decimal
from uuid import UUID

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
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, Qty, TimestampMixin


class StockBalance(Base, TimestampMixin):
    __tablename__ = "stock_balances"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_stock_balances_wh_id"),
        UniqueConstraint(
            "warehouse_id",
            "location_id",
            "product_id",
            "lot_id",
            "status",
            name="uq_stock_balance",
            postgresql_nulls_not_distinct=True,
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_stock_balances_location",
        ),
        ForeignKeyConstraint(
            ["product_id", "lot_id"],
            ["lots.product_id", "lots.id"],
            ondelete="RESTRICT",
            name="fk_stock_balances_lot",
        ),
        CheckConstraint(
            "status IN ('AVAILABLE','QC_HOLD','QUARANTINE','DAMAGED')",
            name="ck_stock_balances_status",
        ),
        CheckConstraint(
            "on_hand_qty >= 0 AND reserved_qty >= 0 AND reserved_qty <= on_hand_qty",
            name="ck_stock_balances_qty",
        ),
        CheckConstraint("version >= 1", name="ck_stock_balances_version"),
        Index(
            "ix_stock_balances_alloc",
            "warehouse_id",
            "product_id",
            "lot_id",
            postgresql_where="status = 'AVAILABLE' AND on_hand_qty > reserved_qty",
        ),
        Index("ix_stock_balances_location", "location_id"),
        Index("ix_stock_balances_product_lot", "product_id", "lot_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    location_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    lot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="AVAILABLE")
    on_hand_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    reserved_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class StockLedger(Base, CreatedAtMixin):
    __tablename__ = "stock_ledger"
    __table_args__ = (
        ForeignKeyConstraint(
            ["warehouse_id", "balance_id"],
            ["stock_balances.warehouse_id", "stock_balances.id"],
            ondelete="RESTRICT",
            name="fk_stock_ledger_balance",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_stock_ledger_location",
        ),
        ForeignKeyConstraint(
            ["product_id", "lot_id"],
            ["lots.product_id", "lots.id"],
            ondelete="RESTRICT",
            name="fk_stock_ledger_lot",
        ),
        CheckConstraint("qty_change <> 0", name="ck_stock_ledger_qty_nonzero"),
        CheckConstraint("balance_after >= 0", name="ck_stock_ledger_balance_after"),
        CheckConstraint(
            "movement_type IN ('RECEIPT','CUSTOMER_RETURN','QC_ACCEPT','QC_REJECT',"
            "'PUTAWAY','PICK','MOVE','REPLENISH','SHIPMENT','SUPPLIER_RETURN','ADJUSTMENT')",
            name="ck_stock_ledger_movement_type",
        ),
        CheckConstraint(
            "source_type IN ('RECEIPT_LINE','WORK_TASK','SHIPMENT','ADJUSTMENT','RETURN_LINE')",
            name="ck_stock_ledger_source_type",
        ),
        CheckConstraint(
            "(movement_type, source_type) IN ("
            "('RECEIPT','RECEIPT_LINE'), ('QC_ACCEPT','RECEIPT_LINE'), ('QC_ACCEPT','RETURN_LINE'),"
            "('QC_REJECT','RECEIPT_LINE'), ('QC_REJECT','RETURN_LINE'),"
            "('CUSTOMER_RETURN','RETURN_LINE'), ('SUPPLIER_RETURN','RETURN_LINE'),"
            "('PUTAWAY','WORK_TASK'), ('PICK','WORK_TASK'), ('MOVE','WORK_TASK'),"
            "('REPLENISH','WORK_TASK'), ('SHIPMENT','SHIPMENT'), ('ADJUSTMENT','ADJUSTMENT'))",
            name="ck_stock_ledger_movement_source_pair",
        ),
        Index("ix_stock_ledger_balance_id", "balance_id", "id"),
        Index("ix_stock_ledger_product_lot_created", "product_id", "lot_id", "created_at"),
        Index("ix_stock_ledger_wh_created", "warehouse_id", "created_at"),
        Index("ix_stock_ledger_source", "source_type", "source_id"),
        Index("ix_stock_ledger_txn", "txn_id"),
        Index("ix_stock_ledger_performer_created", "performed_by", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    txn_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    lot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stock_status: Mapped[str] = mapped_column(Text, nullable=False)
    qty_change: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    movement_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    performed_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class InventoryAdjustment(Base, TimestampMixin):
    __tablename__ = "inventory_adjustments"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_inv_adj_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_inv_adj_wh_code"),
        CheckConstraint(
            "status IN ('DRAFT','PENDING_APPROVAL','POSTED','REJECTED','CANCELLED')",
            name="ck_inv_adj_status",
        ),
        CheckConstraint(
            "reason_code IN ('DAMAGE','LOSS','FOUND','EXPIRED','COUNT_VARIANCE',"
            "'DATA_CORRECTION','MAINTENANCE_USE','STATUS_CHANGE','OTHER')",
            name="ck_inv_adj_reason",
        ),
        CheckConstraint(
            "approved_by IS NULL OR approved_by <> created_by",
            name="ck_inv_adj_sod",
        ),
        CheckConstraint(
            "status <> 'POSTED' OR (posted_at IS NOT NULL AND "
            "(NOT approval_required OR approved_by IS NOT NULL))",
            name="ck_inv_adj_posted",
        ),
        CheckConstraint(
            "status <> 'REJECTED' OR rejection_reason IS NOT NULL",
            name="ck_inv_adj_rejected",
        ),
        Index("ix_inv_adj_wh_status", "warehouse_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="DRAFT")
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    approval_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class InventoryAdjustmentLine(Base, CreatedAtMixin):
    __tablename__ = "inventory_adjustment_lines"
    __table_args__ = (
        UniqueConstraint("adjustment_id", "line_no", name="uq_inv_adj_lines_no"),
        ForeignKeyConstraint(
            ["warehouse_id", "adjustment_id"],
            ["inventory_adjustments.warehouse_id", "inventory_adjustments.id"],
            ondelete="CASCADE",
            name="fk_inv_adj_lines_header",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_inv_adj_lines_location",
        ),
        ForeignKeyConstraint(
            ["product_id", "lot_id"],
            ["lots.product_id", "lots.id"],
            ondelete="RESTRICT",
            name="fk_inv_adj_lines_lot",
        ),
        CheckConstraint("line_no >= 1", name="ck_inv_adj_lines_no"),
        CheckConstraint(
            "stock_status IN ('AVAILABLE','QC_HOLD','QUARANTINE','DAMAGED')",
            name="ck_inv_adj_lines_status",
        ),
        CheckConstraint("qty_delta <> 0", name="ck_inv_adj_lines_delta"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    adjustment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    lot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stock_status: Mapped[str] = mapped_column(Text, nullable=False, server_default="AVAILABLE")
    qty_delta: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
