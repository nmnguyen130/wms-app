from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, ForeignKey, ForeignKeyConstraint, Numeric, Table, Text

from ..base import Base, code, key, retired


class Category(Base):
    __table__ = Table(
        "categories", Base.metadata, key(), code(),
        Column("parent_id", BigInteger, ForeignKey("wms.categories.id"), index=True), retired(),
    )


class Uom(Base):
    __table__ = Table("uoms", Base.metadata, Column("code", Text, primary_key=True))


class Sku(Base):
    __table__ = Table(
        "skus", Base.metadata, key(), code(),
        Column("name", Text, nullable=False),
        Column("category_id", BigInteger, ForeignKey("wms.categories.id"), index=True),
        Column("base_uom", Text, ForeignKey("wms.uoms.code"), nullable=False),
        Column("tracking", Text, nullable=False, server_default="NONE"),
        Column("rotation", Text, nullable=False, server_default="FIFO"),
        Column("discrete", Boolean, nullable=False, server_default="true"),
        Column("requires_qc", Boolean, nullable=False, server_default="false"),
        CheckConstraint("tracking IN ('NONE','LOT','SERIAL','LOT_SERIAL')", name="tracking"),
        CheckConstraint("rotation IN ('FIFO','FEFO') AND (rotation <> 'FEFO' OR tracking IN ('LOT','LOT_SERIAL'))", name="rotation"),
        CheckConstraint("tracking NOT IN ('SERIAL','LOT_SERIAL') OR discrete", name="serial_discrete"),
        retired(),
    )


class SkuUom(Base):
    __table__ = Table(
        "sku_uoms", Base.metadata,
        Column("sku_id", BigInteger, ForeignKey("wms.skus.id"), primary_key=True),
        Column("uom_code", Text, ForeignKey("wms.uoms.code"), primary_key=True),
        Column("factor", Numeric(), nullable=False),
        CheckConstraint("factor > 0 AND factor < 'Infinity'::numeric", name="factor"),
        retired(),
    )


class Barcode(Base):
    __table__ = Table(
        "barcodes", Base.metadata, key(), code(),
        Column("sku_id", BigInteger, nullable=False),
        Column("uom_code", Text, nullable=False),
        ForeignKeyConstraint(["sku_id", "uom_code"], ["wms.sku_uoms.sku_id", "wms.sku_uoms.uom_code"]),
        retired(),
    )
