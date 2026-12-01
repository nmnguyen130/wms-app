from sqlalchemy import BigInteger, Column, ForeignKey, Table, Text

from ..base import Base, key, retired, timestamp


class User(Base):
    __table__ = Table(
        "users", Base.metadata, key(),
        Column("email", Text, nullable=False, unique=True), retired(),
    )


class UserWarehouse(Base):
    __table__ = Table(
        "user_warehouses", Base.metadata,
        Column("user_id", BigInteger, ForeignKey("wms.users.id"), primary_key=True),
        Column("warehouse_id", BigInteger, ForeignKey("wms.warehouses.id"), primary_key=True, index=True),
        timestamp("assigned_at"),
    )
