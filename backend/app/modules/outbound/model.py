from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Numeric, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class SOStatus(StrEnum):
    CONFIRMED = "CONFIRMED"
    ALLOCATED = "ALLOCATED"
    PICKED = "PICKED"
    SHIPPED = "SHIPPED"
    CANCELLED = "CANCELLED"


class PickTaskStatus(StrEnum):
    ASSIGNED = "ASSIGNED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ShipmentStatus(StrEnum):
    READY = "READY"
    SHIPPED = "SHIPPED"
    CANCELLED = "CANCELLED"


SO_TRANSITIONS: dict[str, set[str]] = {
    SOStatus.CONFIRMED.value: {SOStatus.ALLOCATED.value, SOStatus.CANCELLED.value},
    SOStatus.ALLOCATED.value: {SOStatus.PICKED.value, SOStatus.CANCELLED.value},
    SOStatus.PICKED.value: {SOStatus.SHIPPED.value, SOStatus.CANCELLED.value},
}


class SalesOrder(Base):
    __tablename__ = "sales_orders"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    so_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    customer_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("partners.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    warehouse_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    status: Mapped[str] = mapped_column(
        String(30), default=SOStatus.CONFIRMED.value,
        server_default=text(f"'{SOStatus.CONFIRMED.value}'"), nullable=False,
    )
    total_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    lines: Mapped[list["SalesOrderLine"]] = relationship(
        "SalesOrderLine", lazy="selectin", cascade="all, delete-orphan"
    )
    pick_tasks: Mapped[list["PickTask"]] = relationship(
        "PickTask", lazy="selectin", cascade="all, delete-orphan"
    )


class SalesOrderLine(Base):
    __tablename__ = "sales_order_lines"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    sales_order_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    product_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    ordered_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    reserved_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    shipped_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)


class PickTask(Base):
    __tablename__ = "pick_tasks"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    task_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    sales_order_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    warehouse_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_to: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(30), default=PickTaskStatus.ASSIGNED.value,
        server_default=text(f"'{PickTaskStatus.ASSIGNED.value}'"), nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    lines: Mapped[list["PickTaskLine"]] = relationship(
        "PickTaskLine", lazy="selectin", cascade="all, delete-orphan"
    )


class PickTaskLine(Base):
    """Source of truth = stock_balance_id (no duplicate product/location/lot columns)."""

    __tablename__ = "pick_task_lines"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    pick_task_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("pick_tasks.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    so_line_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_order_lines.id", ondelete="RESTRICT"),
        nullable=False,
    )
    stock_balance_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stock_balances.id", ondelete="RESTRICT"),
        nullable=False,
    )
    requested_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    picked_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default=text("0"), nullable=False
    )


class Shipment(Base):
    __tablename__ = "shipments"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    shipment_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    sales_order_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sales_orders.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    pick_task_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("pick_tasks.id", ondelete="RESTRICT"), nullable=False
    )
    warehouse_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    carrier: Mapped[str] = mapped_column(String(100), nullable=False)
    tracking_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), default=ShipmentStatus.READY.value,
        server_default=text(f"'{ShipmentStatus.READY.value}'"), nullable=False,
    )
    shipped_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
