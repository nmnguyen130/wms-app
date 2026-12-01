from sqlalchemy import BigInteger, CheckConstraint, Column, DateTime, ForeignKey, Index, Table, Text, UniqueConstraint, func, text

from ..base import Base, key, quantity, timestamp
from .orders import amount, fk, location, positive, scoped_fk, state


class ReceiptLayer(Base):
    __table__ = Table(
        "receipt_layers", Base.metadata, key(), fk("sku_id", "skus"),
        fk("receipt_line_id", "receipt_lines", True),
        Column("received_at", DateTime(timezone=True), nullable=False, server_default=func.clock_timestamp()),
        UniqueConstraint("id", "sku_id"),
    )


class StockBalance(Base):
    __table__ = Table(
        "stock_balances", Base.metadata, key(), fk("warehouse_id", "warehouses"),
        *location("location_id"), fk("sku_id", "skus"),
        Column("lot_id", BigInteger, index=True), Column("serial_id", BigInteger),
        fk("lpn_id", "license_plates", True),
        Column("stock_status", Text, ForeignKey("wms.stock_statuses.code"), nullable=False),
        fk("layer_id", "receipt_layers"), fk("dispatch_line_id", "dispatch_lines", True),
        Column("receipt_line_id", BigInteger, index=True),
        Column("sample_id", BigInteger, index=True), Column("loan_id", BigInteger, index=True),
        Column("on_hand", quantity, nullable=False, server_default="0"),
        Column("committed", quantity, nullable=False, server_default="0"),
        scoped_fk(["sku_id", "lot_id"], "lots", ["sku_id", "id"]),
        scoped_fk(["sku_id", "serial_id"], "serials", ["sku_id", "id"]),
        scoped_fk(["layer_id", "sku_id"], "receipt_layers", ["id", "sku_id"]),
        scoped_fk(["receipt_line_id", "warehouse_id", "sku_id"], "receipt_lines", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["sample_id", "warehouse_id", "sku_id"], "sample_records", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["loan_id", "sample_id"], "sample_loans", ["id", "sample_id"]),
        CheckConstraint("loan_id IS NULL OR sample_id IS NOT NULL", name="loan_sample"),
        scoped_fk(["dispatch_line_id", "warehouse_id", "location_id", "sku_id"],
                  "dispatch_lines", ["id", "warehouse_id", "transit_location_id", "sku_id"]),
        UniqueConstraint("warehouse_id", "location_id", "sku_id", "lot_id",
                         "serial_id", "lpn_id", "stock_status", "layer_id", "dispatch_line_id",
                         "sample_id", "loan_id", "receipt_line_id",
                         name="uq_stock_position", postgresql_nulls_not_distinct=True),
        UniqueConstraint("id", "warehouse_id", "sku_id"),
        CheckConstraint("committed >= 0 AND committed <= on_hand AND on_hand < 'Infinity'::numeric", name="stock"),
        CheckConstraint("serial_id IS NULL OR on_hand IN (0, 1)", name="serial_quantity"),
        Index("uq_stock_live_serial", "serial_id", unique=True,
              postgresql_where=text("serial_id IS NOT NULL AND on_hand > 0")),
        Index("ix_stock_candidates", "warehouse_id", "sku_id", "layer_id",
              postgresql_where=text("stock_status = 'AVAILABLE' AND on_hand > committed")),
    )


class StockReservation(Base):
    __table__ = Table(
        "stock_reservations", Base.metadata, key(), fk("warehouse_id", "warehouses"), fk("sku_id", "skus"),
        Column("sales_line_id", BigInteger, index=True), Column("transfer_line_id", BigInteger, index=True),
        amount(), positive(), Column("released", quantity, nullable=False, server_default="0"),
        Column("fulfilled", quantity, nullable=False, server_default="0"),
        Column("expires_at", DateTime(timezone=True)),
        timestamp("created_at"),
        scoped_fk(["sales_line_id", "warehouse_id", "sku_id"], "sales_order_lines", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["transfer_line_id", "warehouse_id", "sku_id"], "transfer_lines", ["id", "warehouse_id", "sku_id"]),
        CheckConstraint("num_nonnulls(sales_line_id, transfer_line_id) = 1", name="source"),
        CheckConstraint("released >= 0 AND fulfilled >= 0 AND released + fulfilled <= qty", name="progress"),
        UniqueConstraint("id", "warehouse_id", "sku_id"),
        Index("ix_reservation_open", "warehouse_id", "sku_id", "expires_at",
              postgresql_where=text("released + fulfilled < qty")),
    )


class Allocation(Base):
    __table__ = Table(
        "allocations", Base.metadata, key(), fk("reservation_id", "stock_reservations"),
        fk("position_id", "stock_balances"), fk("warehouse_id", "warehouses"), fk("sku_id", "skus"),
        fk("origin_position_id", "stock_balances"), amount(), positive(),
        *state("ALLOCATED", "STAGED", "CONSUMED", "RELEASED"),
        scoped_fk(["reservation_id", "warehouse_id", "sku_id"], "stock_reservations", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["position_id", "warehouse_id", "sku_id"], "stock_balances", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["origin_position_id", "warehouse_id", "sku_id"], "stock_balances", ["id", "warehouse_id", "sku_id"]),
        UniqueConstraint("id", "warehouse_id", "sku_id"),
    )


class PickConfirmation(Base):
    __table__ = Table(
        "pick_confirmations", Base.metadata, key(), Column("allocation_id", BigInteger, nullable=False, index=True),
        fk("wave_id", "waves", True), fk("sales_line_id", "sales_order_lines"),
        fk("sales_order_id", "sales_orders"), fk("warehouse_id", "warehouses"), fk("sku_id", "skus"),
        *location("staging_location_id"), amount(), positive(),
        Column("staged_allocation_id", BigInteger, index=True),
        scoped_fk(["allocation_id", "warehouse_id", "sku_id"], "allocations", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["staged_allocation_id", "warehouse_id", "sku_id"], "allocations", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["sales_line_id", "sales_order_id", "warehouse_id", "sku_id"],
                  "sales_order_lines", ["id", "order_id", "warehouse_id", "sku_id"]),
        scoped_fk(["wave_id", "sales_line_id"], "wave_lines", ["wave_id", "sales_line_id"]),
        UniqueConstraint("id", "sales_order_id", "warehouse_id"),
        timestamp("created_at"),
    )


class PackageItem(Base):
    __table__ = Table(
        "package_items", Base.metadata, key(), fk("package_id", "packages"),
        fk("pick_id", "pick_confirmations"), fk("sales_order_id", "sales_orders"),
        fk("warehouse_id", "warehouses"), amount(), positive(),
        scoped_fk(["package_id", "sales_order_id", "warehouse_id"],
                  "packages", ["id", "sales_order_id", "warehouse_id"]),
        scoped_fk(["pick_id", "sales_order_id", "warehouse_id"],
                  "pick_confirmations", ["id", "sales_order_id", "warehouse_id"]),
        UniqueConstraint("package_id", "pick_id"),
    )
