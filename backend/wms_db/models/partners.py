from sqlalchemy import BigInteger, Column, ForeignKey, Table, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB

from ..base import Base, code, key, retired


class Partner(Base):
    __table__ = Table(
        "partners", Base.metadata, key(), code(), Column("name", Text, nullable=False), retired(),
    )


class PartnerRole(Base):
    __table__ = Table(
        "partner_roles", Base.metadata,
        Column("partner_id", BigInteger, ForeignKey("wms.partners.id"), primary_key=True),
        Column("role", Text, primary_key=True),
    )


class PartnerAddress(Base):
    __table__ = Table(
        "partner_addresses", Base.metadata, key(),
        Column("partner_id", BigInteger, ForeignKey("wms.partners.id"), nullable=False),
        Column("address", JSONB, nullable=False),
        UniqueConstraint("partner_id", "id"), retired(),
    )
