from sqlalchemy import BigInteger, CheckConstraint, Column, ForeignKey, Numeric, Table, Text

from ..base import Base, code, key
from .orders import fk, location, scoped_fk, state


class AdjustmentReason(Base):
    __table__ = Table(
        "adjustment_reasons", Base.metadata, Column("code", Text, primary_key=True),
    )


class Adjustment(Base):
    __table__ = Table(
        "adjustments", Base.metadata, key(), code(), fk("warehouse_id", "warehouses"),
        *location("location_id"), fk("sku_id", "skus"),
        Column("reason", Text, ForeignKey("wms.adjustment_reasons.code"), nullable=False),
        Column("delta", Numeric(), nullable=False),
        CheckConstraint("delta <> 0 AND abs(delta) < 1e18 AND delta = round(delta, 6)", name="delta"),
        *state("DRAFT", "APPROVED", "CANCELLED"),
    )


class CycleCount(Base):
    __table__ = Table(
        "cycle_counts", Base.metadata, key(), code(), fk("warehouse_id", "warehouses"),
        *location("location_id"), *state("DRAFT", "APPROVED", "CANCELLED"),
    )


class CountObservation(Base):
    __table__ = Table(
        "count_observations", Base.metadata, key(), fk("count_id", "cycle_counts"),
        fk("sku_id", "skus"), Column("lot_id", BigInteger), Column("serial_id", BigInteger),
        fk("lpn_id", "license_plates", True),
        Column("stock_status", Text, ForeignKey("wms.stock_statuses.code"), nullable=False),
        Column("expected_qty", Numeric(), nullable=False),
        Column("observed_qty", Numeric(), nullable=False),
        CheckConstraint("expected_qty >= 0 AND expected_qty < 1e18 AND expected_qty = round(expected_qty, 6) "
                        "AND observed_qty >= 0 AND observed_qty < 1e18 AND observed_qty = round(observed_qty, 6)",
                        name="count"),
        scoped_fk(["sku_id", "lot_id"], "lots", ["sku_id", "id"]),
        scoped_fk(["sku_id", "serial_id"], "serials", ["sku_id", "id"]),
    )
