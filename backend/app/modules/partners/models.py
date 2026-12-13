from sqlalchemy import BigInteger, Boolean, CheckConstraint, Identity, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import TimestampMixin


class Partner(Base, TimestampMixin):
    __tablename__ = "partners"
    __table_args__ = (
        CheckConstraint(
            "is_supplier OR is_customer OR is_carrier",
            name="ck_partners_at_least_one_role",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_supplier: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_customer: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_carrier: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    tax_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    contact_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
