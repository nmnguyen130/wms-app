from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class SampleCategory(StrEnum):
    QC_RETENTION = "QC_RETENTION"
    COMMERCIAL = "COMMERCIAL"
    RD_TEST = "RD_TEST"


class SampleStatus(StrEnum):
    ACTIVE = "ACTIVE"
    QUARANTINED = "QUARANTINED"
    EXPIRED = "EXPIRED"
    DISPOSED = "DISPOSED"


class SampleLoanStatus(StrEnum):
    CHECKED_OUT = "CHECKED_OUT"
    RETURNED = "RETURNED"
    CONSUMED = "CONSUMED"


class SampleRecord(Base):
    """Physical sample held in vault location — separate from sellable stock."""

    __tablename__ = "sample_records"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    sample_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    warehouse_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("warehouses.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    vault_location_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False
    )
    product_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False, index=True,
    )
    lot_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("lots.id", ondelete="SET NULL"), nullable=True
    )
    category: Mapped[str] = mapped_column(
        String(30), default=SampleCategory.QC_RETENTION.value,
        server_default=text(f"'{SampleCategory.QC_RETENTION.value}'"), nullable=False,
    )
    initial_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    available_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    loaned_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(30), default=SampleStatus.ACTIVE.value,
        server_default=text(f"'{SampleStatus.ACTIVE.value}'"), nullable=False, index=True,
    )
    custodian_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    disposal_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    loans: Mapped[list["SampleLoan"]] = relationship(
        "SampleLoan", lazy="selectin", cascade="all, delete-orphan"
    )


class SampleLoan(Base):
    __tablename__ = "sample_loans"

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    loan_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    sample_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("sample_records.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    borrower_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    issued_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(200), nullable=False)
    loan_qty: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    returned_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    consumed_qty: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), default=Decimal("0"), server_default=text("0"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(30), default=SampleLoanStatus.CHECKED_OUT.value,
        server_default=text(f"'{SampleLoanStatus.CHECKED_OUT.value}'"), nullable=False,
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    return_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
