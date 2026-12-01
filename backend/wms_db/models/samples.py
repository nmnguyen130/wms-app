from sqlalchemy import BigInteger, Column, Table, UniqueConstraint

from ..base import Base, code, key
from .orders import amount, fk, location, positive, scoped_fk, state


class SampleRecord(Base):
    __table__ = Table(
        "sample_records", Base.metadata, key(), code(), fk("warehouse_id", "warehouses"),
        fk("sku_id", "skus"), *location("vault_location_id"),
        Column("receipt_line_id", BigInteger, nullable=False, index=True),
        amount(), positive(), *state("RELEASED", "CANCELLED"),
        scoped_fk(["receipt_line_id", "warehouse_id", "sku_id"], "receipt_lines",
                  ["id", "warehouse_id", "sku_id"]),
        UniqueConstraint("id", "warehouse_id", "sku_id"),
    )


class SampleLoan(Base):
    __table__ = Table(
        "sample_loans", Base.metadata, key(), code(), fk("sample_id", "sample_records"),
        fk("borrower_id", "partners"), amount(), positive(),
        *state("RELEASED", "CANCELLED"),
        UniqueConstraint("id", "sample_id"),
    )
