from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.types import CreatedAtMixin, TimestampMixin


class User(Base, TimestampMixin):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "is_service_account OR password_hash IS NOT NULL",
            name="ck_users_password_required",
        ),
        CheckConstraint("token_version >= 1", name="ck_users_token_version"),
        CheckConstraint("failed_login_attempts >= 0", name="ck_users_failed_attempts"),
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    employee_code: Mapped[str | None] = mapped_column(Text, unique=True, nullable=True)
    phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    is_service_account: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    failed_login_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")


class UserWarehouseRole(Base, CreatedAtMixin):
    __tablename__ = "user_warehouse_roles"
    __table_args__ = (
        CheckConstraint(
            "role IN ('WAREHOUSE_MANAGER','SUPERVISOR','OPERATOR','QC_INSPECTOR',"
            "'INVENTORY_CONTROLLER','PROCUREMENT','SALES','DRIVER','MAINTENANCE_TECH','VIEWER')",
            name="ck_uwr_role",
        ),
        Index("ix_uwr_warehouse_role", "warehouse_id", "role"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), primary_key=True
    )
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), primary_key=True
    )
    role: Mapped[str] = mapped_column(Text, primary_key=True)


class RefreshToken(Base, CreatedAtMixin):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="ck_refresh_tokens_expires"),
        Index(
            "ix_refresh_tokens_user_active",
            "user_id",
            postgresql_where="revoked_at IS NULL",
        ),
    )

    jti: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
