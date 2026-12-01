from sqlalchemy import Index, PrimaryKeyConstraint, UniqueConstraint

from ..base import Base
from . import (
    audit, catalog, fulfillment, identity, inventory, inventory_control, inventory_identity,
    orders, partners, posting, receiving, samples, transfers, warehouses,
)

for table in Base.metadata.tables.values():
    indexed = {
        next(iter(constraint.columns)).name
        for constraint in (*table.constraints, *table.indexes)
        if isinstance(constraint, (PrimaryKeyConstraint, UniqueConstraint, Index))
        and constraint.columns
        and not (isinstance(constraint, Index) and constraint.dialect_options["postgresql"]["where"] is not None)
    }
    for column in sorted({next(iter(fk.columns)).name for fk in table.foreign_key_constraints} - indexed):
        Index(None, table.c[column])

__all__ = [
    "audit", "catalog", "fulfillment", "identity", "inventory", "inventory_control",
    "inventory_identity", "orders", "partners", "posting", "receiving", "samples",
    "transfers", "warehouses",
]
