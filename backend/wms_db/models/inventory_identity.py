from sqlalchemy import BigInteger, CheckConstraint, Column, Date, ForeignKey, ForeignKeyConstraint, Table, Text, UniqueConstraint

from ..base import Base, code, key, retired


class Lot(Base):
    __table__ = Table(
        "lots", Base.metadata, key(),
        Column("sku_id", BigInteger, ForeignKey("wms.skus.id"), nullable=False),
        Column("code", Text, nullable=False),
        Column("manufactured_on", Date), Column("expires_on", Date),
        CheckConstraint("expires_on >= manufactured_on", name="dates"),
        UniqueConstraint("sku_id", "id"), UniqueConstraint("sku_id", "code"),
    )


class Serial(Base):
    __table__ = Table(
        "serials", Base.metadata, key(),
        Column("sku_id", BigInteger, ForeignKey("wms.skus.id"), nullable=False),
        Column("lot_id", BigInteger),
        Column("code", Text, nullable=False),
        ForeignKeyConstraint(["sku_id", "lot_id"], ["wms.lots.sku_id", "wms.lots.id"]),
        UniqueConstraint("sku_id", "id"), UniqueConstraint("sku_id", "code"),
    )


class LicensePlate(Base):
    __table__ = Table(
        "license_plates", Base.metadata, key(), code(),
        Column("parent_id", BigInteger, ForeignKey("wms.license_plates.id"), index=True),
        Column("kind", Text, nullable=False),
        CheckConstraint("kind IN ('PALLET','TOTE','CARTON')", name="kind"), retired(),
    )


class StockStatus(Base):
    __table__ = Table("stock_statuses", Base.metadata, Column("code", Text, primary_key=True))


class WarehouseSku(Base):
    __table__ = Table(
        "warehouse_skus", Base.metadata,
        Column("warehouse_id", BigInteger, ForeignKey("wms.warehouses.id"), primary_key=True),
        Column("sku_id", BigInteger, ForeignKey("wms.skus.id"), primary_key=True, index=True),
    )
