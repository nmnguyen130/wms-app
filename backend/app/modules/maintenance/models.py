from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, Money, Qty, TimestampMixin


class Asset(Base, TimestampMixin):
    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_assets_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_assets_wh_code"),
        CheckConstraint(
            "asset_type IN ('FORKLIFT','PALLET_JACK','SCANNER','PRINTER',"
            "'CONVEYOR','RACKING','VEHICLE','OTHER')",
            name="ck_assets_type",
        ),
        CheckConstraint(
            "status IN ('AVAILABLE','IN_MAINTENANCE','OUT_OF_SERVICE','RETIRED')",
            name="ck_assets_status",
        ),
        CheckConstraint("capacity_kg IS NULL OR capacity_kg > 0", name="ck_assets_capacity"),
        CheckConstraint(
            "asset_type <> 'VEHICLE' OR license_plate IS NOT NULL",
            name="ck_assets_vehicle_plate",
        ),
        Index(
            "uq_assets_license_plate",
            "license_plate",
            unique=True,
            postgresql_where="license_plate IS NOT NULL",
        ),
        Index("ix_assets_wh_type_status", "warehouse_id", "asset_type", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    asset_type: Mapped[str] = mapped_column(Text, nullable=False)
    serial_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    license_plate: Mapped[str | None] = mapped_column(Text, nullable=True)
    capacity_kg: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="AVAILABLE")
    commissioned_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AssetAssignment(Base, CreatedAtMixin):
    __tablename__ = "asset_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["warehouse_id", "asset_id"],
            ["assets.warehouse_id", "assets.id"],
            ondelete="RESTRICT",
            name="fk_asset_assignments_asset",
        ),
        CheckConstraint(
            "released_at IS NULL OR released_at >= assigned_at",
            name="ck_asset_assignments_released",
        ),
        Index(
            "uq_asset_assignments_active",
            "asset_id",
            unique=True,
            postgresql_where="released_at IS NULL",
        ),
        Index(
            "ix_asset_assignments_user",
            "user_id",
            postgresql_where="released_at IS NULL",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    asset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MaintenancePlan(Base, TimestampMixin):
    __tablename__ = "maintenance_plans"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_maint_plans_wh_id"),
        ForeignKeyConstraint(
            ["warehouse_id", "asset_id"],
            ["assets.warehouse_id", "assets.id"],
            ondelete="RESTRICT",
            name="fk_maint_plans_asset",
        ),
        CheckConstraint("interval_days > 0", name="ck_maint_plans_interval"),
        CheckConstraint("lead_days >= 0", name="ck_maint_plans_lead"),
        Index("ix_maint_plans_active_due", "is_active", "next_due_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    asset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    interval_days: Mapped[int] = mapped_column(Integer, nullable=False)
    lead_days: Mapped[int] = mapped_column(Integer, nullable=False, server_default="7")
    next_due_date: Mapped[date] = mapped_column(Date, nullable=False)
    last_completed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )


class MaintenanceOrder(Base, TimestampMixin):
    __tablename__ = "maintenance_orders"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_maint_orders_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_maint_orders_wh_code"),
        ForeignKeyConstraint(
            ["warehouse_id", "asset_id"],
            ["assets.warehouse_id", "assets.id"],
            ondelete="RESTRICT",
            name="fk_maint_orders_asset",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "plan_id"],
            ["maintenance_plans.warehouse_id", "maintenance_plans.id"],
            ondelete="RESTRICT",
            name="fk_maint_orders_plan",
        ),
        CheckConstraint(
            "order_type IN ('PREVENTIVE','CORRECTIVE','INSPECTION')",
            name="ck_maint_orders_type",
        ),
        CheckConstraint(
            "status IN ('REQUESTED','APPROVED','ASSIGNED','IN_PROGRESS',"
            "'WAITING_PARTS','COMPLETED','CLOSED','REJECTED','CANCELLED')",
            name="ck_maint_orders_status",
        ),
        CheckConstraint("priority BETWEEN 1 AND 10", name="ck_maint_orders_priority"),
        CheckConstraint(
            "verified_by IS NULL OR completed_by IS NULL OR verified_by <> completed_by",
            name="ck_maint_orders_sod",
        ),
        CheckConstraint(
            "status NOT IN ('APPROVED','ASSIGNED','IN_PROGRESS','WAITING_PARTS',"
            "'COMPLETED','CLOSED') OR approved_by IS NOT NULL",
            name="ck_maint_orders_approved",
        ),
        CheckConstraint(
            "status NOT IN ('ASSIGNED','IN_PROGRESS','WAITING_PARTS') OR "
            "(assigned_to IS NOT NULL OR external_vendor IS NOT NULL)",
            name="ck_maint_orders_assigned",
        ),
        CheckConstraint(
            "status NOT IN ('COMPLETED','CLOSED') OR "
            "(completed_by IS NOT NULL AND completed_at IS NOT NULL)",
            name="ck_maint_orders_completed",
        ),
        CheckConstraint(
            "status <> 'CLOSED' OR (verified_by IS NOT NULL AND verified_at IS NOT NULL)",
            name="ck_maint_orders_closed",
        ),
        CheckConstraint(
            "status NOT IN ('REJECTED','CANCELLED') OR cancel_reason IS NOT NULL",
            name="ck_maint_orders_cancel_reason",
        ),
        CheckConstraint(
            "downtime_ended_at IS NULL OR "
            "(downtime_started_at IS NOT NULL AND downtime_ended_at >= downtime_started_at)",
            name="ck_maint_orders_downtime",
        ),
        Index("ix_maint_orders_wh_status_prio", "warehouse_id", "status", "priority"),
        Index("ix_maint_orders_asset_created", "asset_id", "created_at"),
        Index("ix_maint_orders_assignee_status", "assigned_to", "status"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    asset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    plan_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    order_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="REQUESTED")
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="5")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    requested_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    approved_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_to: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    assigned_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_vendor: Mapped[str | None] = mapped_column(Text, nullable=True)
    scheduled_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    downtime_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    downtime_ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class MaintenanceOrderPart(Base, CreatedAtMixin):
    __tablename__ = "maintenance_order_parts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["warehouse_id", "maintenance_order_id"],
            ["maintenance_orders.warehouse_id", "maintenance_orders.id"],
            ondelete="CASCADE",
            name="fk_maint_parts_order",
        ),
        CheckConstraint("qty > 0", name="ck_maint_parts_qty"),
        CheckConstraint("unit_cost >= 0", name="ck_maint_parts_cost"),
        Index("ix_maint_parts_order", "maintenance_order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    maintenance_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=True
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Money, nullable=False, server_default="0")
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
