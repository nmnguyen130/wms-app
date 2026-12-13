from datetime import datetime

from sqlalchemy import DateTime, FetchedValue, Numeric, func
from sqlalchemy.orm import Mapped, mapped_column

Qty = Numeric(18, 4)
Money = Numeric(18, 4)


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class UpdatedAtMixin:
    # Maintained by PostgreSQL BEFORE UPDATE trigger `set_updated_at()`;
    # server_onupdate=FetchedValue() informs SQLAlchemy without duplicating onupdate SQL.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        server_onupdate=FetchedValue(),
        nullable=False,
    )


class TimestampMixin(CreatedAtMixin, UpdatedAtMixin):
    pass
