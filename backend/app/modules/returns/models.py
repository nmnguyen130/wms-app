from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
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
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, Qty, TimestampMixin


class ReturnOrder(Base, TimestampMixin):
    __tablename__ = "return_orders"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_return_orders_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_return_orders_wh_code"),
        ForeignKeyConstraint(
            ["warehouse_id", "sales_order_id"],
            ["sales_orders.warehouse_id", "sales_orders.id"],
            ondelete="RESTRICT",
            name="fk_return_orders_so",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "receipt_id"],
            ["receipts.warehouse_id", "receipts.id"],
            ondelete="RESTRICT",
            name="fk_return_orders_receipt",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_return_orders_location",
        ),
        CheckConstraint(
            "return_type IN ('CUSTOMER','SUPPLIER')",
            name="ck_return_orders_type",
        ),
        CheckConstraint(
            "status IN ('REQUESTED','APPROVED','IN_PROGRESS','COMPLETED','REJECTED','CANCELLED')",
            name="ck_return_orders_status",
        ),
        CheckConstraint(
            "reason_code IN ('DEFECTIVE','DAMAGED','WRONG_ITEM','EXPIRED',"
            "'OVERSHIPPED','CUSTOMER_REMORSE','DELIVERY_FAILED','OTHER')",
            name="ck_return_orders_reason",
        ),
        CheckConstraint(
            "return_type = 'CUSTOMER' OR sales_order_id IS NULL",
            name="ck_return_orders_cust_so",
        ),
        CheckConstraint(
            "return_type = 'SUPPLIER' OR receipt_id IS NULL",
            name="ck_return_orders_supp_rcv",
        ),
        CheckConstraint(
            "return_type <> 'CUSTOMER' OR status IN ('REQUESTED','REJECTED','CANCELLED') "
            "OR location_id IS NOT NULL",
            name="ck_return_orders_cust_loc",
        ),
        CheckConstraint(
            "approved_by IS NULL OR approved_by <> created_by",
            name="ck_return_orders_sod",
        ),
        CheckConstraint(
            "status NOT IN ('APPROVED','IN_PROGRESS','COMPLETED') OR approved_by IS NOT NULL",
            name="ck_return_orders_approved",
        ),
        CheckConstraint(
            "status NOT IN ('REJECTED','CANCELLED') OR cancel_reason IS NOT NULL",
            name="ck_return_orders_cancel_reason",
        ),
        Index("ix_return_orders_wh_status", "warehouse_id", "status"),
        Index("ix_return_orders_partner", "partner_id"),
        Index(
            "ix_return_orders_so",
            "sales_order_id",
            postgresql_where="sales_order_id IS NOT NULL",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    return_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="REQUESTED")
    partner_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("partners.id", ondelete="RESTRICT"), nullable=False
    )
    sales_order_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    receipt_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reason_code: Mapped[str] = mapped_column(Text, nullable=False)
    location_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ReturnOrderLine(Base, CreatedAtMixin):
    __tablename__ = "return_order_lines"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_return_lines_wh_id"),
        UniqueConstraint("return_order_id", "line_no", name="uq_return_lines_no"),
        UniqueConstraint("warehouse_id", "product_id", "id", name="uq_return_lines_wh_prod_id"),
        ForeignKeyConstraint(
            ["warehouse_id", "return_order_id"],
            ["return_orders.warehouse_id", "return_orders.id"],
            ondelete="CASCADE",
            name="fk_return_lines_header",
        ),
        ForeignKeyConstraint(
            ["product_id", "lot_id"],
            ["lots.product_id", "lots.id"],
            ondelete="RESTRICT",
            name="fk_return_lines_lot",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "sales_order_line_id"],
            ["sales_order_lines.warehouse_id", "sales_order_lines.id"],
            ondelete="RESTRICT",
            name="fk_return_lines_so_line",
        ),
        CheckConstraint("line_no >= 1", name="ck_return_lines_no"),
        CheckConstraint("expected_qty > 0", name="ck_return_lines_expected"),
        CheckConstraint("actual_qty >= 0", name="ck_return_lines_actual"),
        CheckConstraint(
            "disposition IS NULL OR disposition IN ('RESTOCK','QUARANTINE','SCRAP')",
            name="ck_return_lines_disposition",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    return_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    lot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sales_order_line_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expected_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    actual_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    disposition: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
