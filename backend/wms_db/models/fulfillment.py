from sqlalchemy import BigInteger, Column, Table, UniqueConstraint

from ..base import Base, code, key
from .orders import fk, location, scoped_fk, state


class Wave(Base):
    __table__ = Table(
        "waves", Base.metadata, key(), code(), fk("warehouse_id", "warehouses"),
        *state("DRAFT", "RELEASED", "CLOSED", "CANCELLED"),
        UniqueConstraint("id", "warehouse_id"),
    )


class WaveLine(Base):
    __table__ = Table(
        "wave_lines", Base.metadata,
        Column("wave_id", BigInteger, primary_key=True),
        Column("sales_line_id", BigInteger, primary_key=True, index=True),
        Column("warehouse_id", BigInteger, nullable=False),
        Column("sku_id", BigInteger, nullable=False),
        scoped_fk(["wave_id", "warehouse_id"], "waves", ["id", "warehouse_id"]),
        scoped_fk(["sales_line_id", "warehouse_id", "sku_id"], "sales_order_lines", ["id", "warehouse_id", "sku_id"]),
    )


class Shipment(Base):
    __table__ = Table(
        "shipments", Base.metadata, key(), code(), fk("warehouse_id", "warehouses"),
        fk("carrier_id", "partners", True), *location("staging_location_id"),
        *state("DRAFT", "RELEASED", "CANCELLED"), UniqueConstraint("id", "warehouse_id"),
    )


class Package(Base):
    __table__ = Table(
        "packages", Base.metadata, key(), code(),
        fk("sales_order_id", "sales_orders"), fk("warehouse_id", "warehouses"),
        fk("shipment_id", "shipments", True), *state("OPEN", "PACKED", "CANCELLED"),
        scoped_fk(["sales_order_id", "warehouse_id"], "sales_orders", ["id", "warehouse_id"]),
        scoped_fk(["shipment_id", "warehouse_id"], "shipments", ["id", "warehouse_id"]),
        UniqueConstraint("id", "sales_order_id", "warehouse_id"),
    )
