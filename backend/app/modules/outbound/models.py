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
    SmallInteger,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, Money, Qty, TimestampMixin


class SalesOrder(Base, TimestampMixin):
    __tablename__ = "sales_orders"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_so_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_so_wh_code"),
        CheckConstraint(
            "status IN ('DRAFT','CONFIRMED','ALLOCATED','PICKING','PICKED',"
            "'PARTIALLY_SHIPPED','SHIPPED','DELIVERED','CANCELLED')",
            name="ck_so_status",
        ),
        CheckConstraint("priority BETWEEN 1 AND 10", name="ck_so_priority"),
        CheckConstraint(
            "status = 'DRAFT' OR status = 'CANCELLED' OR ship_to_address IS NOT NULL",
            name="ck_so_ship_to",
        ),
        Index("ix_so_wh_status_ship_date", "warehouse_id", "status", "requested_ship_date"),
        Index("ix_so_customer", "customer_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    customer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("partners.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="DRAFT")
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="5")
    requested_ship_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ship_to_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    ship_to_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    ship_to_phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    carrier_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("partners.id", ondelete="RESTRICT"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SalesOrderLine(Base, CreatedAtMixin):
    __tablename__ = "sales_order_lines"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_so_lines_wh_id"),
        UniqueConstraint("sales_order_id", "line_no", name="uq_so_lines_no"),
        UniqueConstraint("warehouse_id", "product_id", "id", name="uq_so_lines_wh_prod_id"),
        ForeignKeyConstraint(
            ["warehouse_id", "sales_order_id"],
            ["sales_orders.warehouse_id", "sales_orders.id"],
            ondelete="CASCADE",
            name="fk_so_lines_header",
        ),
        CheckConstraint("line_no >= 1", name="ck_so_lines_no"),
        CheckConstraint("ordered_qty > 0", name="ck_so_lines_ordered"),
        CheckConstraint(
            "reserved_qty >= 0 AND picked_qty >= 0 AND shipped_qty >= 0 AND cancelled_qty >= 0",
            name="ck_so_lines_nonneg",
        ),
        CheckConstraint("shipped_qty <= picked_qty", name="ck_so_lines_shipped_le_picked"),
        CheckConstraint(
            "reserved_qty + picked_qty + cancelled_qty <= ordered_qty",
            name="ck_so_lines_total_cap",
        ),
        CheckConstraint("unit_price >= 0", name="ck_so_lines_unit_price"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sales_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    ordered_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    reserved_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    picked_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    shipped_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    cancelled_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False, server_default="0")
    unit_price: Mapped[Decimal] = mapped_column(Money, nullable=False, server_default="0")


class Shipment(Base, TimestampMixin):
    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_shipments_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_shipments_wh_code"),
        ForeignKeyConstraint(
            ["warehouse_id", "sales_order_id"],
            ["sales_orders.warehouse_id", "sales_orders.id"],
            ondelete="RESTRICT",
            name="fk_shipments_so",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "staging_location_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_shipments_staging",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "delivery_trip_id"],
            ["delivery_trips.warehouse_id", "delivery_trips.id"],
            ondelete="RESTRICT",
            name="fk_shipments_trip",
        ),
        CheckConstraint(
            "status IN ('PACKING','PACKED','SHIPPED','DELIVERED','FAILED','RETURNED','CANCELLED')",
            name="ck_shipments_status",
        ),
        CheckConstraint(
            "carrier_id IS NULL OR delivery_trip_id IS NULL",
            name="ck_shipments_carrier_xor_trip",
        ),
        CheckConstraint(
            "status NOT IN ('SHIPPED','DELIVERED','FAILED','RETURNED') OR "
            "(num_nonnulls(carrier_id, delivery_trip_id) = 1 "
            "AND shipped_by IS NOT NULL AND shipped_at IS NOT NULL)",
            name="ck_shipments_shipped_fields",
        ),
        CheckConstraint(
            "status <> 'DELIVERED' OR delivered_at IS NOT NULL", name="ck_shipments_deliv"
        ),
        CheckConstraint(
            "status <> 'FAILED' OR failure_reason IS NOT NULL", name="ck_shipments_fail"
        ),
        Index(
            "uq_shipments_carrier_tracking",
            "carrier_id",
            "tracking_number",
            unique=True,
            postgresql_where="tracking_number IS NOT NULL",
        ),
        Index("ix_shipments_so", "sales_order_id"),
        Index("ix_shipments_wh_status", "warehouse_id", "status"),
        Index("ix_shipments_trip_stop", "delivery_trip_id", "stop_sequence"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sales_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="PACKING")
    staging_location_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    carrier_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("partners.id", ondelete="RESTRICT"), nullable=True
    )
    delivery_trip_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stop_sequence: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    tracking_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    shipped_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_to_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    pod_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class Package(Base, CreatedAtMixin):
    __tablename__ = "packages"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_packages_wh_id"),
        UniqueConstraint("shipment_id", "id", name="uq_packages_ship_id"),
        ForeignKeyConstraint(
            ["warehouse_id", "shipment_id"],
            ["shipments.warehouse_id", "shipments.id"],
            ondelete="RESTRICT",
            name="fk_packages_shipment",
        ),
        ForeignKeyConstraint(
            ["shipment_id", "parent_package_id"],
            ["packages.shipment_id", "packages.id"],
            ondelete="RESTRICT",
            name="fk_packages_parent",
        ),
        CheckConstraint(
            "package_type IN ('CARTON','PALLET','CRATE','OTHER')",
            name="ck_packages_type",
        ),
        CheckConstraint(
            "gross_weight_kg IS NULL OR gross_weight_kg >= 0",
            name="ck_packages_weight",
        ),
        CheckConstraint(
            "parent_package_id IS NULL OR (parent_package_id <> id AND package_type <> 'PALLET')",
            name="ck_packages_parent",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    shipment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    package_type: Mapped[str] = mapped_column(Text, nullable=False)
    parent_package_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    gross_weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )


class PackageItem(Base, CreatedAtMixin):
    __tablename__ = "package_items"
    __table_args__ = (
        UniqueConstraint(
            "package_id",
            "sales_order_line_id",
            "lot_id",
            name="uq_package_items_pkg_line_lot",
            postgresql_nulls_not_distinct=True,
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "package_id"],
            ["packages.warehouse_id", "packages.id"],
            ondelete="RESTRICT",
            name="fk_package_items_pkg",
        ),
        ForeignKeyConstraint(
            ["warehouse_id", "product_id", "sales_order_line_id"],
            [
                "sales_order_lines.warehouse_id",
                "sales_order_lines.product_id",
                "sales_order_lines.id",
            ],
            ondelete="RESTRICT",
            name="fk_package_items_so_line",
        ),
        ForeignKeyConstraint(
            ["product_id", "lot_id"],
            ["lots.product_id", "lots.id"],
            ondelete="RESTRICT",
            name="fk_package_items_lot",
        ),
        CheckConstraint("qty > 0", name="ck_package_items_qty"),
        Index("ix_package_items_so_line", "sales_order_line_id"),
        Index("ix_package_items_lot", "lot_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    package_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sales_order_line_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    packed_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )


class DeliveryTrip(Base, TimestampMixin):
    __tablename__ = "delivery_trips"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_delivery_trips_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_delivery_trips_wh_code"),
        ForeignKeyConstraint(
            ["warehouse_id", "vehicle_asset_id"],
            ["assets.warehouse_id", "assets.id"],
            ondelete="RESTRICT",
            name="fk_delivery_trips_vehicle",
        ),
        CheckConstraint(
            "status IN ('PLANNED','LOADING','IN_TRANSIT','COMPLETED','CANCELLED')",
            name="ck_delivery_trips_status",
        ),
        CheckConstraint(
            "completed_at IS NULL OR departed_at IS NULL OR completed_at >= departed_at",
            name="ck_delivery_trips_times",
        ),
        Index("ix_delivery_trips_driver_status", "driver_user_id", "status"),
        Index("ix_delivery_trips_wh_date", "warehouse_id", "planned_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="PLANNED")
    vehicle_asset_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    driver_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    planned_date: Mapped[date] = mapped_column(Date, nullable=False)
    departed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class ShipmentEvent(Base, CreatedAtMixin):
    __tablename__ = "shipment_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["warehouse_id", "shipment_id"],
            ["shipments.warehouse_id", "shipments.id"],
            ondelete="RESTRICT",
            name="fk_shipment_events_shipment",
        ),
        CheckConstraint(
            "event_type IN ('PICKED_UP','IN_TRANSIT','OUT_FOR_DELIVERY',"
            "'DELIVERED','DELIVERY_ATTEMPT_FAILED','EXCEPTION','OTHER')",
            name="ck_shipment_events_type",
        ),
        CheckConstraint(
            "source IN ('MANUAL','CARRIER_API')",
            name="ck_shipment_events_source",
        ),
        Index("ix_shipment_events_shipment_occurred", "shipment_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    shipment_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    location_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="MANUAL")
    recorded_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
