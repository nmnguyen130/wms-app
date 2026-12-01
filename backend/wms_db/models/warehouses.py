from sqlalchemy import BigInteger, Boolean, CheckConstraint, Column, ForeignKey, ForeignKeyConstraint, Table, Text, UniqueConstraint

from ..base import Base, code, key, retired


class Warehouse(Base):
    __table__ = Table(
        "warehouses", Base.metadata, key(), code(),
        Column("name", Text, nullable=False),
        Column("timezone", Text, nullable=False, server_default="UTC"), retired(),
    )


class Zone(Base):
    __table__ = Table(
        "zones", Base.metadata, key(),
        Column("warehouse_id", BigInteger, ForeignKey("wms.warehouses.id"), nullable=False),
        Column("code", Text, nullable=False),
        Column("kind", Text, nullable=False),
        UniqueConstraint("warehouse_id", "id"), UniqueConstraint("warehouse_id", "code"),
        retired(),
    )


class Location(Base):
    __table__ = Table(
        "locations", Base.metadata, key(),
        Column("warehouse_id", BigInteger, nullable=False),
        Column("zone_id", BigInteger, nullable=False),
        Column("parent_id", BigInteger, index=True),
        Column("code", Text, nullable=False),
        Column("barcode", Text, unique=True),
        Column("kind", Text, nullable=False),
        Column("status", Text, nullable=False, server_default="ACTIVE"),
        Column("can_store", Boolean, nullable=False, server_default="true"),
        Column("mixed_skus", Boolean, nullable=False, server_default="true"),
        Column("mixed_lots", Boolean, nullable=False, server_default="true"),
        CheckConstraint("kind IN ('STRUCTURE','STORAGE','RECEIVING','STAGING','TRANSIT','SAMPLE','LOAN')", name="kind"),
        CheckConstraint("status IN ('ACTIVE','BLOCKED','HOLD')", name="status"),
        CheckConstraint("kind <> 'STRUCTURE' OR NOT can_store", name="structure"),
        ForeignKeyConstraint(["warehouse_id", "zone_id"], ["wms.zones.warehouse_id", "wms.zones.id"]),
        ForeignKeyConstraint(["warehouse_id", "zone_id", "parent_id"],
                             ["wms.locations.warehouse_id", "wms.locations.zone_id", "wms.locations.id"]),
        UniqueConstraint("warehouse_id", "zone_id", "id"),
        UniqueConstraint("warehouse_id", "id"), UniqueConstraint("warehouse_id", "code"),
        retired(),
    )
