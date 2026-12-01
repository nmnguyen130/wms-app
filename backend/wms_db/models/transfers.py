from sqlalchemy import BigInteger, CheckConstraint, Column, Table, UniqueConstraint

from ..base import Base, code, key
from .orders import amount, fk, location, positive, scoped_fk, state


class Transfer(Base):
    __table__ = Table(
        "transfers", Base.metadata, key(), code(),
        fk("warehouse_id", "warehouses"), fk("destination_id", "warehouses"),
        *state("DRAFT", "RELEASED", "CLOSED", "CANCELLED"),
        CheckConstraint("warehouse_id <> destination_id", name="distinct_warehouses"),
        UniqueConstraint("id", "warehouse_id", "destination_id"),
    )


class TransferLine(Base):
    __table__ = Table(
        "transfer_lines", Base.metadata, key(), fk("transfer_id", "transfers"),
        Column("warehouse_id", BigInteger, nullable=False),
        Column("destination_id", BigInteger, nullable=False), fk("sku_id", "skus"),
        amount(), positive(),
        scoped_fk(["transfer_id", "warehouse_id", "destination_id"], "transfers",
                  ["id", "warehouse_id", "destination_id"]),
        UniqueConstraint("id", "warehouse_id", "destination_id", "sku_id"),
        UniqueConstraint("id", "warehouse_id", "sku_id"),
    )


class DispatchLine(Base):
    __table__ = Table(
        "dispatch_lines", Base.metadata, key(), fk("transfer_line_id", "transfer_lines"),
        Column("warehouse_id", BigInteger, nullable=False),
        Column("destination_id", BigInteger, nullable=False),
        Column("sku_id", BigInteger, nullable=False),
        *location("transit_location_id"), amount(), positive(),
        scoped_fk(["transfer_line_id", "warehouse_id", "destination_id", "sku_id"],
                  "transfer_lines", ["id", "warehouse_id", "destination_id", "sku_id"]),
        UniqueConstraint("id", "destination_id", "sku_id"),
        UniqueConstraint("id", "warehouse_id", "transit_location_id", "sku_id"),
    )
