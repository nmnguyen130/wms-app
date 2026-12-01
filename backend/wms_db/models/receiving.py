from sqlalchemy import BigInteger, CheckConstraint, Column, Table, Text, UniqueConstraint

from ..base import Base, code, key
from .orders import amount, fk, line, location, positive, scoped_fk, state


class Asn(Base):
    __table__ = Table(
        "asns", Base.metadata, key(), code(), fk("warehouse_id", "warehouses"),
        fk("supplier_id", "partners"), *state("DRAFT", "RELEASED", "CLOSED", "CANCELLED"),
        UniqueConstraint("id", "warehouse_id"),
    )


class AsnLine(Base):
    __table__ = line(
        "asn_lines", "asns", Column("purchase_line_id", BigInteger, index=True),
        scoped_fk(["purchase_line_id", "warehouse_id", "sku_id"], "purchase_order_lines",
                  ["id", "warehouse_id", "sku_id"]),
    )


class Receipt(Base):
    __table__ = Table(
        "receipts", Base.metadata, key(), code(), fk("warehouse_id", "warehouses"),
        *location("receiving_location_id"), *state("DRAFT", "RELEASED", "CLOSED", "CANCELLED"),
        UniqueConstraint("id", "warehouse_id"),
    )


class ReceiptLine(Base):
    __table__ = Table(
        "receipt_lines", Base.metadata, key(), fk("receipt_id", "receipts"),
        Column("warehouse_id", BigInteger, nullable=False), fk("sku_id", "skus"),
        Column("source_kind", Text, nullable=False),
        Column("purchase_line_id", BigInteger, index=True),
        Column("asn_line_id", BigInteger, index=True),
        Column("return_line_id", BigInteger, index=True),
        Column("dispatch_line_id", BigInteger, index=True),
        amount(), positive(),
        scoped_fk(["receipt_id", "warehouse_id"], "receipts", ["id", "warehouse_id"]),
        scoped_fk(["purchase_line_id", "warehouse_id", "sku_id"], "purchase_order_lines", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["asn_line_id", "warehouse_id", "sku_id"], "asn_lines", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["return_line_id", "warehouse_id", "sku_id"], "return_lines", ["id", "warehouse_id", "sku_id"]),
        scoped_fk(["dispatch_line_id", "warehouse_id", "sku_id"], "dispatch_lines", ["id", "destination_id", "sku_id"]),
        CheckConstraint("""
            source_kind IN ('UNSCHEDULED','PO','ASN','RMA','TRANSFER')
            AND (purchase_line_id IS NOT NULL) = (source_kind = 'PO')
            AND (asn_line_id IS NOT NULL) = (source_kind = 'ASN')
            AND (return_line_id IS NOT NULL) = (source_kind = 'RMA')
            AND (dispatch_line_id IS NOT NULL) = (source_kind = 'TRANSFER')
        """, name="source"),
        UniqueConstraint("id", "warehouse_id", "sku_id"),
    )


def receipt_work(name, *columns):
    return Table(
        name, Base.metadata, key(), fk("receipt_line_id", "receipt_lines"),
        Column("warehouse_id", BigInteger, nullable=False),
        Column("sku_id", BigInteger, nullable=False), amount(), positive(),
        scoped_fk(["receipt_line_id", "warehouse_id", "sku_id"], "receipt_lines",
                  ["id", "warehouse_id", "sku_id"]),
        *columns,
    )


class QcDecision(Base):
    __table__ = receipt_work(
        "qc_decisions", *state("APPROVED", "CANCELLED"),
        Column("disposition", Text, nullable=False),
        CheckConstraint("disposition IN ('ACCEPT','REJECT')", name="disposition"),
    )


class PutawayTask(Base):
    __table__ = receipt_work(
        "putaway_tasks", *location("destination_location_id"),
        *state("RELEASED", "CANCELLED"),
    )
