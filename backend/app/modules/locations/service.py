from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.locations.models import Location
from app.modules.locations.schemas import (
    LocationCreate,
    LocationRead,
    LocationTreeNode,
    LocationUpdate,
)


async def list_locations(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    location_type: str | None = None,
    parent_id: int | None = None,
    is_pickable: bool | None = None,
    can_store_inventory: bool | None = None,
    is_active: bool | None = None,
    search: str | None = None,
) -> Page[LocationRead]:
    stmt = select(Location).where(Location.warehouse_id == warehouse_id)
    if location_type is not None:
        stmt = stmt.where(Location.location_type == location_type)
    if parent_id is not None:
        stmt = stmt.where(Location.parent_id == parent_id)
    if is_pickable is not None:
        stmt = stmt.where(Location.is_pickable == is_pickable)
    if can_store_inventory is not None:
        stmt = stmt.where(Location.can_store_inventory == can_store_inventory)
    if is_active is not None:
        stmt = stmt.where(Location.is_active == is_active)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            Location.code.ilike(term) | Location.name.ilike(term) | Location.barcode.ilike(term)
        )

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Location.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([LocationRead.model_validate(r) for r in rows], total, params)


async def get_location(db: AsyncSession, warehouse_id: int, location_id: int) -> Location:
    loc = (
        await db.execute(
            select(Location).where(
                Location.warehouse_id == warehouse_id, Location.id == location_id
            )
        )
    ).scalar_one_or_none()
    if loc is None:
        raise NotFoundError(f"Location {location_id} not found in warehouse {warehouse_id}")
    return loc


async def get_location_by_barcode(db: AsyncSession, warehouse_id: int, barcode: str) -> Location:
    term = barcode.strip()
    loc = (
        await db.execute(
            select(Location).where(
                Location.warehouse_id == warehouse_id,
                (Location.barcode == term) | (Location.code == term.upper()),
            )
        )
    ).scalar_one_or_none()
    if loc is None:
        raise NotFoundError(f"Location '{barcode}' not found in warehouse {warehouse_id}")
    return loc


async def get_location_tree(db: AsyncSession, warehouse_id: int) -> list[LocationTreeNode]:
    rows = (
        (
            await db.execute(
                select(Location)
                .where(Location.warehouse_id == warehouse_id)
                .order_by(Location.id.asc())
            )
        )
        .scalars()
        .all()
    )
    nodes: dict[int, LocationTreeNode] = {}
    for row in rows:
        base = LocationRead.model_validate(row)
        nodes[row.id] = LocationTreeNode(**base.model_dump(), children=[])

    roots: list[LocationTreeNode] = []
    for node in nodes.values():
        if node.parent_id is not None and node.parent_id in nodes:
            nodes[node.parent_id].children.append(node)
        else:
            roots.append(node)
    return roots


async def _ensure_no_cycle(
    db: AsyncSession, warehouse_id: int, location_id: int, new_parent_id: int
) -> None:
    if new_parent_id == location_id:
        raise BadRequestError("Location cannot be its own parent")
    seen = {location_id}
    curr: int | None = new_parent_id
    while curr is not None:
        if curr in seen:
            raise BadRequestError("Location hierarchy cycle detected")
        seen.add(curr)
        parent = await get_location(db, warehouse_id, curr)
        curr = parent.parent_id


async def create_location(
    db: AsyncSession, warehouse_id: int, data: LocationCreate, actor_id: int
) -> Location:
    if data.parent_id is not None:
        await get_location(db, warehouse_id, data.parent_id)

    dup_code = (
        await db.execute(
            select(Location.id).where(
                Location.warehouse_id == warehouse_id, Location.code == data.code
            )
        )
    ).scalar_one_or_none()
    if dup_code is not None:
        raise ConflictError(f"Location code '{data.code}' already exists in warehouse")

    if data.barcode is not None:
        dup_bc = (
            await db.execute(
                select(Location.id).where(
                    Location.warehouse_id == warehouse_id, Location.barcode == data.barcode
                )
            )
        ).scalar_one_or_none()
        if dup_bc is not None:
            raise ConflictError(f"Location barcode '{data.barcode}' already exists in warehouse")

    loc = Location(
        warehouse_id=warehouse_id,
        parent_id=data.parent_id,
        code=data.code,
        name=data.name,
        barcode=data.barcode,
        location_type=data.location_type,
        can_store_inventory=data.can_store_inventory,
        is_pickable=data.is_pickable,
        pick_sequence=data.pick_sequence,
        max_capacity=data.max_capacity,
    )
    db.add(loc)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="location",
        entity_id=loc.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        details={"code": loc.code, "location_type": loc.location_type},
    )
    await db.refresh(loc)
    return loc


async def update_location(
    db: AsyncSession,
    warehouse_id: int,
    location_id: int,
    data: LocationUpdate,
    actor_id: int,
) -> Location:
    loc = await get_location(db, warehouse_id, location_id)

    if data.parent_id is not None and data.parent_id != loc.parent_id:
        await _ensure_no_cycle(db, warehouse_id, location_id, data.parent_id)

    new_storable = (
        data.can_store_inventory
        if data.can_store_inventory is not None
        else loc.can_store_inventory
    )
    new_pickable = data.is_pickable if data.is_pickable is not None else loc.is_pickable
    if new_pickable:
        if not new_storable:
            raise BadRequestError("is_pickable requires can_store_inventory=True")
        if loc.location_type not in ("STORAGE", "PICKING"):
            raise BadRequestError("is_pickable is only allowed for STORAGE or PICKING locations")

    if data.barcode is not None and data.barcode != loc.barcode:
        dup_bc = (
            await db.execute(
                select(Location.id).where(
                    Location.warehouse_id == warehouse_id,
                    Location.barcode == data.barcode,
                    Location.id != location_id,
                )
            )
        ).scalar_one_or_none()
        if dup_bc is not None:
            raise ConflictError(f"Location barcode '{data.barcode}' already exists in warehouse")

    if data.is_active is False and loc.is_active:
        has_stock = (
            await db.execute(
                text(
                    "SELECT 1 FROM stock_balances "
                    "WHERE warehouse_id = :wh AND location_id = :loc AND on_hand_qty > 0 LIMIT 1"
                ),
                {"wh": warehouse_id, "loc": location_id},
            )
        ).scalar_one_or_none()
        if has_stock is not None:
            raise ConflictError("Cannot deactivate location with on_hand_qty > 0")

        has_open_tasks = (
            await db.execute(
                text(
                    "SELECT 1 FROM work_tasks "
                    "WHERE warehouse_id = :wh AND to_location_id = :loc "
                    "AND status IN ('PENDING','SKIPPED') LIMIT 1"
                ),
                {"wh": warehouse_id, "loc": location_id},
            )
        ).scalar_one_or_none()
        if has_open_tasks is not None:
            raise ConflictError("Cannot deactivate location referenced by open work tasks")

    for field in (
        "parent_id",
        "name",
        "barcode",
        "can_store_inventory",
        "is_pickable",
        "pick_sequence",
        "max_capacity",
        "is_active",
    ):
        val = getattr(data, field)
        if val is not None:
            setattr(loc, field, val)

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="location",
        entity_id=loc.id,
        action="UPDATE",
        warehouse_id=warehouse_id,
    )
    await db.refresh(loc)
    return loc


async def suggest_putaway_location(
    db: AsyncSession, warehouse_id: int, product_id: int
) -> Location | None:
    """Prefer an active STORAGE/PICKING bin already holding this product."""
    existing_bin = (
        await db.execute(
            select(Location)
            .where(
                Location.warehouse_id == warehouse_id,
                Location.is_active.is_(True),
                Location.can_store_inventory.is_(True),
                Location.location_type.in_(("STORAGE", "PICKING")),
                Location.id.in_(
                    text(
                        "SELECT location_id FROM stock_balances "
                        "WHERE warehouse_id = :wh AND product_id = :pid AND on_hand_qty > 0"
                    ).bindparams(wh=warehouse_id, pid=product_id)
                ),
            )
            .order_by(Location.pick_sequence.asc().nulls_last(), Location.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing_bin is not None:
        return existing_bin

    return (
        await db.execute(
            select(Location)
            .where(
                Location.warehouse_id == warehouse_id,
                Location.is_active.is_(True),
                Location.can_store_inventory.is_(True),
                Location.location_type.in_(("STORAGE", "PICKING")),
            )
            .order_by(Location.pick_sequence.asc().nulls_last(), Location.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
