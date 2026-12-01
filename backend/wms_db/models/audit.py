from sqlalchemy import CheckConstraint, Column, Index, Table, Text
from sqlalchemy.dialects.postgresql import JSONB

from ..base import Base, key, timestamp
from .orders import fk


class AuditEvent(Base):
    __table__ = Table(
        "audit_log", Base.metadata, key(), fk("actor_id", "users", True),
        Column("actor_type", Text, nullable=False, server_default="USER"),
        Column("action", Text, nullable=False),
        Column("entity", Text, nullable=False), Column("entity_id", Text, nullable=False),
        Column("request_id", Text, nullable=False, index=True),
        Column("changes", JSONB, nullable=False),
        CheckConstraint("(actor_type = 'USER' AND actor_id IS NOT NULL) OR "
                        "(actor_type = 'SYSTEM' AND actor_id IS NULL)", name="actor"),
        timestamp("occurred_at"), Index("ix_audit_entity", "entity", "entity_id", "occurred_at"),
    )
