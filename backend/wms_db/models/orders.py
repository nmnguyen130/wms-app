from sqlalchemy import BigInteger, CheckConstraint, Column, ForeignKey, ForeignKeyConstraint, Numeric, Table, Text, UniqueConstraint

from ..base import Base, code, key


def fk(name, target, nullable=False):
    return Column(name, BigInteger, ForeignKey(f"wms.{target}.id"), nullable=nullable, index=True)


def scoped_fk(fields, table, targets):
    return ForeignKeyConstraint(fields, [f"wms.{table}.{target}" for target in targets])


def amount(name="qty"):
    return Column(name, Numeric(), nullable=False)


def positive(name="qty"):
    return CheckConstraint(
        f"{name} > 0 AND {name} < 1e18 AND {name} = round({name}, 6)", name=f"{name}_positive"
    )


def state(*states, name="status"):
    values = ", ".join(repr(value) for value in states)
    return (
        Column(name, Text, nullable=False, server_default=states[0]),
        CheckConstraint(f"{name} IN ({values})", name=name),
    )


def order(name):
    return Table(
        name, Base.metadata, key(), code(),
        fk("warehouse_id", "warehouses"), fk("partner_id", "partners"),
        *state("DRAFT", "RELEASED", "CLOSED", "CANCELLED"),
        UniqueConstraint("id", "warehouse_id"),
    )


def line(name, parent, *columns):
    return Table(
        name, Base.metadata, key(),
        Column("order_id", BigInteger, nullable=False, index=True),
        Column("warehouse_id", BigInteger, nullable=False),
        fk("sku_id", "skus"), amount(), positive(),
        scoped_fk(["order_id", "warehouse_id"], parent, ["id", "warehouse_id"]),
        UniqueConstraint("id", "warehouse_id", "sku_id"),
        UniqueConstraint("id", "sku_id"),
        UniqueConstraint("id", "order_id", "warehouse_id", "sku_id"),
        *columns,
    )


def location(name, warehouse="warehouse_id", nullable=False):
    return (
        Column(name, BigInteger, nullable=nullable, index=True),
        scoped_fk([warehouse, name], "locations", ["warehouse_id", "id"]),
    )


class PurchaseOrder(Base):
    __table__ = order("purchase_orders")


class PurchaseOrderLine(Base):
    __table__ = line("purchase_order_lines", "purchase_orders")


class SalesOrder(Base):
    __table__ = order("sales_orders")


class SalesOrderLine(Base):
    __table__ = line("sales_order_lines", "sales_orders")


class ReturnOrder(Base):
    __table__ = order("return_orders")


class ReturnLine(Base):
    __table__ = line(
        "return_lines", "return_orders", Column("sales_line_id", BigInteger, index=True),
        scoped_fk(["sales_line_id", "sku_id"], "sales_order_lines", ["id", "sku_id"]),
    )
