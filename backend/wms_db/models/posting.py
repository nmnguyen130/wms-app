from sqlalchemy import BigInteger, CheckConstraint, Column, ForeignKey, Integer, Numeric, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

from ..base import Base, key, quantity, timestamp
from .orders import fk


SOURCES = {
    "RECEIPT": "receipt_line_id",
    "QC": "qc_id",
    "PUTAWAY": "putaway_id",
    "PICK": "pick_id",
    "SHIP": "package_item_id",
    "DISPATCH": "dispatch_line_id",
    "ADJUST": "adjustment_id",
    "COUNT": "observation_id",
    "SAMPLE": "sample_id",
    "LOAN": "loan_id",
    "LOAN_RETURN": "loan_id",
    "REVERSE": "reversal_of",
}

SOURCE_TABLES = {
    "receipt_line_id": "receipt_lines", "qc_id": "qc_decisions", "putaway_id": "putaway_tasks",
    "pick_id": "pick_confirmations", "package_item_id": "package_items", "dispatch_line_id": "dispatch_lines",
    "adjustment_id": "adjustments", "observation_id": "count_observations", "sample_id": "sample_records",
    "loan_id": "sample_loans", "reversal_of": "stock_postings",
}


class PostingRequest(Base):
    __table__ = Table(
        "posting_requests", Base.metadata, Column("request_key", Text, primary_key=True),
        Column("kind", Text, nullable=False), fk("actor_id", "users"),
        Column("input", JSONB, nullable=False), Column("result", JSONB), timestamp("created_at"),
    )


class StockPosting(Base):
    __table__ = Table(
        "stock_postings", Base.metadata, key(),
        Column("request_key", Text, ForeignKey("wms.posting_requests.request_key"), unique=True, nullable=False),
        Column("kind", Text, nullable=False), fk("actor_id", "users"),
        *(fk(column, target, True) for column, target in SOURCE_TABLES.items()),
        CheckConstraint(
            " OR ".join(
                f"(kind = '{kind}' AND {column} IS NOT NULL)"
                for kind, column in SOURCES.items()
            ) + " OR (kind = 'MOVE' AND num_nonnulls(" + ", ".join(SOURCE_TABLES) + ") = 0)",
            name="source_kind",
        ),
        CheckConstraint("num_nonnulls(" + ", ".join(SOURCE_TABLES) + ") <= 1", name="single_source"),
        timestamp("posted_at"),
    )


class StockLedgerEntry(Base):
    __table__ = Table(
        "stock_ledger", Base.metadata,
        Column("posting_id", BigInteger, ForeignKey("wms.stock_postings.id"), primary_key=True),
        Column("line_no", Integer, primary_key=True), fk("position_id", "stock_balances"),
        Column("delta", quantity, nullable=False),
        Column("entered_qty", Numeric(), nullable=False),
        Column("entered_uom", Text, ForeignKey("wms.uoms.code"), nullable=False),
        Column("conversion", Numeric(), nullable=False),
        CheckConstraint("abs(delta) > 0 AND abs(delta) < 'Infinity'::numeric "
                        "AND entered_qty * conversion = abs(delta) AND conversion > 0",
                        name="quantity"),
    )


class DispatchAllocation(Base):
    __table__ = Table(
        "dispatch_allocations", Base.metadata,
        Column("posting_id", BigInteger, ForeignKey("wms.stock_postings.id"), primary_key=True),
        Column("allocation_id", BigInteger, ForeignKey("wms.allocations.id"), primary_key=True, index=True),
    )
