from sqlalchemy import BigInteger, Column, DateTime, MetaData, Numeric, Text, func
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    metadata = MetaData(
        schema="wms",
        naming_convention={
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_N_name)s",
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "pk": "pk_%(table_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        },
    )


quantity = Numeric(24, 6)


def key():
    return Column("id", BigInteger, primary_key=True)


def retired():
    return Column("deleted_at", DateTime(timezone=True))


def timestamp(name):
    return Column(name, DateTime(timezone=True), nullable=False, server_default=func.now())


def code(name="code"):
    return Column(name, Text, nullable=False, unique=True)
