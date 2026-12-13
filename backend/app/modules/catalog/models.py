from datetime import date
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, Money, Qty, TimestampMixin


class Category(Base, TimestampMixin):
    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")


class Uom(Base, CreatedAtMixin):
    __tablename__ = "uoms"
    __table_args__ = (CheckConstraint("decimals BETWEEN 0 AND 4", name="ck_uoms_decimals"),)

    code: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    decimals: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")


class Product(Base, TimestampMixin):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("length(trim(sku)) > 0", name="ck_products_sku_nonblank"),
        CheckConstraint("unit_price >= 0", name="ck_products_unit_price"),
        CheckConstraint("cost_price >= 0", name="ck_products_cost_price"),
        CheckConstraint(
            "NOT requires_expiry OR requires_lot", name="ck_products_expiry_requires_lot"
        ),
        Index("ix_products_category_id", "category_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    category_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("categories.id", ondelete="RESTRICT"), nullable=True
    )
    sku: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_uom: Mapped[str] = mapped_column(
        Text, ForeignKey("uoms.code", ondelete="RESTRICT"), nullable=False
    )
    unit_price: Mapped[Decimal] = mapped_column(Money, nullable=False, server_default="0")
    cost_price: Mapped[Decimal] = mapped_column(Money, nullable=False, server_default="0")
    requires_lot: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    requires_expiry: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    requires_qc: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")


class ProductUom(Base, CreatedAtMixin):
    __tablename__ = "product_uoms"
    __table_args__ = (
        CheckConstraint("base_qty > 0", name="ck_product_uoms_base_qty"),
        CheckConstraint(
            "barcode IS NULL OR length(trim(barcode)) > 0",
            name="ck_product_uoms_barcode_nonblank",
        ),
        CheckConstraint("weight_kg IS NULL OR weight_kg >= 0", name="ck_product_uoms_weight"),
    )

    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), primary_key=True
    )
    uom_code: Mapped[str] = mapped_column(
        Text, ForeignKey("uoms.code", ondelete="RESTRICT"), primary_key=True
    )
    base_qty: Mapped[Decimal] = mapped_column(Qty, nullable=False)
    barcode: Mapped[str | None] = mapped_column(Text, unique=True, nullable=True)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)


class Lot(Base, CreatedAtMixin):
    __tablename__ = "lots"
    __table_args__ = (
        UniqueConstraint("product_id", "lot_number", name="uq_lots_product_number"),
        UniqueConstraint("product_id", "id", name="uq_lots_product_id"),
        CheckConstraint(
            "expiry_date IS NULL OR manufactured_date IS NULL OR expiry_date >= manufactured_date",
            name="ck_lots_dates",
        ),
        Index("ix_lots_product_expiry", "product_id", "expiry_date"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), nullable=False
    )
    lot_number: Mapped[str] = mapped_column(Text, nullable=False)
    supplier_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("partners.id", ondelete="RESTRICT"), nullable=True
    )
    manufactured_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
