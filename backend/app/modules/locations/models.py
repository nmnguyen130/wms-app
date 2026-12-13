from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import Qty, TimestampMixin

LOCATION_TYPES = (
    "RECEIVING",
    "STORAGE",
    "PICKING",
    "STAGING",
    "PACKING",
    "QC_HOLD",
    "QUARANTINE",
    "RETURNS",
)


class Location(Base, TimestampMixin):
    __tablename__ = "locations"
    __table_args__ = (
        UniqueConstraint("warehouse_id", "id", name="uq_locations_wh_id"),
        UniqueConstraint("warehouse_id", "code", name="uq_locations_wh_code"),
        UniqueConstraint("warehouse_id", "barcode", name="uq_locations_wh_barcode"),
        ForeignKeyConstraint(
            ["warehouse_id", "parent_id"],
            ["locations.warehouse_id", "locations.id"],
            ondelete="RESTRICT",
            name="fk_locations_parent",
        ),
        CheckConstraint(
            "location_type IN ('RECEIVING','STORAGE','PICKING','STAGING',"
            "'PACKING','QC_HOLD','QUARANTINE','RETURNS')",
            name="ck_locations_type",
        ),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_locations_no_self_parent"),
        CheckConstraint(
            "NOT is_pickable OR can_store_inventory", name="ck_locations_pickable_storable"
        ),
        CheckConstraint(
            "NOT is_pickable OR location_type IN ('STORAGE','PICKING')",
            name="ck_locations_pickable_type",
        ),
        CheckConstraint(
            "pick_sequence IS NULL OR pick_sequence >= 0", name="ck_locations_pick_seq"
        ),
        CheckConstraint("max_capacity IS NULL OR max_capacity > 0", name="ck_locations_capacity"),
        Index(
            "ix_locations_wh_type_active",
            "warehouse_id",
            "location_type",
            postgresql_where="is_active",
        ),
        Index(
            "ix_locations_wh_pick_seq",
            "warehouse_id",
            "pick_sequence",
            postgresql_where="is_pickable",
        ),
        Index("ix_locations_parent_id", "parent_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=False
    )
    parent_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    barcode: Mapped[str | None] = mapped_column(Text, nullable=True)
    location_type: Mapped[str] = mapped_column(Text, nullable=False)
    can_store_inventory: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="true"
    )
    is_pickable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    pick_sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_capacity: Mapped[Decimal | None] = mapped_column(Qty, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
