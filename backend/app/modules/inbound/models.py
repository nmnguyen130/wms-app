from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, Money, Qty, TimestampMixin


class PurchaseOrder(Base, TimestampMixin):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_po_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_po_wh_code"),
        CheckConstraint(
            "status IN ('DRAFT','ISSUED','PARTIALLY_RECEIVED','COMPLETED','CANCELLED')",
            name="ck_po_status",
        ),
        CheckConstraint(
            "status = 'DRAFT' OR status = 'CANCELLED' OR "
            "(issued_by IS NOT NULL AND issued_at IS NOT NULL)",
            name="ck_po_issued_fields",
        ),
        Index("ix_po_wh_status", "warehouse_id", "status"),
        Index("ix_po_supplier", "supplier_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    supplier_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("partners.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="DRAFT")
    expected_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    issued_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PurchaseOrderLine(Base, CreatedAtMixin):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "line_no", name="uq_po_lines_no"),
        UniqueConstraint("warehouse_id", "product_id", "id", name="uq_po_lines_wh_prod_id"),
        ForeignKeyConstraint(
            ["warehouse_id", "purchase_order_id"],
            ["purchase_orders.warehouse_id", "purchase_orders.id"],
            ondelete="CASCADE",
            name="fk_po_lines_header",
        ),
        CheckConstraint("line_no >= 1", name="ck_po_lines_line_no"),
        CheckConstraint("ordered_qty > 0", name="ck_po_lines_ordered_qty"),
        CheckConstraint("received_qty >= 0", name="ck_po_lines_received_qty"),
        CheckConstraint("over_receipt_pct BETWEEN 0 AND 100", name="ck_po_lines_over_pct"),
        CheckConstraint("unit_price >= 0", name="ck_po_lines_unit_price"),
        CheckConstraint(
            "received_qty <= ordered_qty * (1 + over_receipt_pct / 100)",
            name="ck_po_lines_max_received",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    ordered_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    received_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    over_receipt_pct: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, server_default="0"
    )
    unit_price: Mapped[Decimal] = mapped_column(Money, nullable=False, server_default="0")


class Receipt(Base, TimestampMixin):
    __tablename__ = "receipts"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_receipts_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_receipts_wh_code"),
        ForeignKeyConstraint(
            ["warehouse_id", "purchase_order_id"],
            ["purchase_orders.warehouse_id", "purchase_orders.id"],
            ondelete="RESTRICT",
            name="fk_receipts_po",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "receiving_location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_receipts_location",
        ),
        CheckConstraint("status IN ('OPEN','CLOSED','CANCELLED')", name="ck_receipts_status"),
        CheckConstraint(
            "(status = 'CLOSED') = (closed_at IS NOT NULL) OR status = 'CANCELLED'",
            name="ck_receipts_closed_at",
        ),
        Index("ix_receipts_wh_status", "warehouse_id", "status"),
        Index("ix_receipts_po", "purchase_order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    receiving_location_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="OPEN")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReceiptLine(Base, CreatedAtMixin):
    __tablename__ = "receipt_lines"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_receipt_lines_wh_id"),
        UniqueConstraint(
            "receipt_id",
            "po_line_id",
            "lot_id",
            name="uq_receipt_lines_rec_poline_lot",
            postgresql_nulls_not_distinct=True,
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "receipt_id"],
            ["receipts.warehouse_id", "receipts.id"],
            ondelete="CASCADE",
            name="fk_receipt_lines_receipt",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "product_id", "po_line_id"],
            [
                "purchase_order_lines.warehouse_id",
                "purchase_order_lines.product_id",
                "purchase_order_lines.id",
            ],
            ondelete="RESTRICT",
            name="fk_receipt_lines_po_line",
        ),
        ForeignKeyConstraint(
            ["product_id", "lot_id"],
            ["lots.product_id", "lots.id"],
            ondelete="RESTRICT",
            name="fk_receipt_lines_lot",
        ),
        CheckConstraint("received_qty > 0", name="ck_receipt_lines_received"),
        CheckConstraint("accepted_qty >= 0", name="ck_receipt_lines_accepted"),
        CheckConstraint("rejected_qty >= 0", name="ck_receipt_lines_rejected"),
        CheckConstraint(
            "qc_status IN ('NOT_REQUIRED','PENDING','PASSED','PARTIAL','FAILED')",
            name="ck_receipt_lines_qc_status",
        ),
        CheckConstraint("accepted_qty + rejected_qty <= received_qty", name="ck_receipt_lines_sum"),
        CheckConstraint(
            "qc_status <> 'NOT_REQUIRED' OR accepted_qty = received_qty",
            name="ck_receipt_lines_not_req",
        ),
        CheckConstraint(
            "qc_status <> 'PENDING' OR (accepted_qty = 0 AND rejected_qty = 0)",
            name="ck_receipt_lines_pending",
        ),
        CheckConstraint(
            "qc_status NOT IN ('PASSED','PARTIAL','FAILED') OR "
            "(accepted_qty + rejected_qty = received_qty AND inspected_by IS NOT NULL "
            "AND inspected_at IS NOT NULL)",
            name="ck_receipt_lines_inspected",
        ),
        CheckConstraint(
            "rejected_qty = 0 OR reject_reason IS NOT NULL",
            name="ck_receipt_lines_reject_reason",
        ),
        Index("ix_receipt_lines_po_line", "po_line_id"),
        Index("ix_receipt_lines_lot", "lot_id"),
        Index(
            "ix_receipt_lines_qc_pending",
            "receipt_id",
            postgresql_where="qc_status = 'PENDING'",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    receipt_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    po_line_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    received_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    accepted_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    rejected_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    qc_status: Mapped[str] = mapped_column(Text, nullable=False)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    qc_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    received_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    inspected_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    inspected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
