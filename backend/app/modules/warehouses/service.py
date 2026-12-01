from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.pagination import PageParams
from app.modules.audit.service import record_audit
from app.modules.auth.model import User
from app.modules.warehouses.model import Location, Warehouse
from app.modules.warehouses.schemas import (
    LocationCreate,
    LocationTreeNode,
    LocationUpdate,
    WarehouseCreate,
    WarehouseUpdate,
)
from app.security.permissions import (
    enforce_warehouse_scope,
    resolve_warehouse_filter,
)


class WarehouseService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def _user_warehouse_ids(self, user: User) -> list[UUID] | None:
        """None = all warehouses (admin)."""
        from app.security.permissions import Role, is_super_admin

        if is_super_admin(user.role) or user.role == Role.ADMIN.value:
            return None
        rows = (
            await self.db.execute(
                text("SELECT warehouse_id FROM user_warehouses WHERE user_id = :uid"),
                {"uid": user.id},
            )
        ).all()
        return [row[0] for row in rows]

    async def get_warehouse(self, user: User, warehouse_id: UUID) -> Warehouse:
        allowed = await self._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, warehouse_id)
        wh = await self.db.get(Warehouse, warehouse_id)
        if not wh:
            raise AppException.not_found("Warehouse not found")
        return wh

    async def create_warehouse(self, user: User, data: WarehouseCreate) -> Warehouse:
        code = data.code.strip().upper()
        existing = await self.db.scalar(select(Warehouse).where(Warehouse.code == code))
        if existing:
            raise AppException.conflict(f"Warehouse code '{code}' already exists")

        wh = Warehouse(code=code, name=data.name.strip(), address=data.address)
        self.db.add(wh)
        await self.db.flush()
        record_audit(
            self.db,
            actor_id=user.id,
            action="WAREHOUSE_CREATED",
            entity_type="Warehouse",
            entity_id=wh.id,
            details=f"code={code}",
        )
        return wh

    async def update_warehouse(
        self, user: User, warehouse_id: UUID, data: WarehouseUpdate
    ) -> Warehouse:
        wh = await self.get_warehouse(user, warehouse_id)
        if data.name is not None:
            wh.name = data.name.strip()
        if data.address is not None:
            wh.address = data.address
        if data.is_active is not None:
            wh.is_active = data.is_active
        record_audit(
            self.db,
            actor_id=user.id,
            action="WAREHOUSE_UPDATED",
            entity_type="Warehouse",
            entity_id=wh.id,
        )
        await self.db.flush()
        return wh

    async def list_warehouses(
        self, user: User, params: PageParams
    ) -> tuple[list[Warehouse], int]:
        allowed = await self._user_warehouse_ids(user)
        if allowed is not None and not allowed:
            return [], 0

        stmt = select(Warehouse)
        count_stmt = select(func.count()).select_from(Warehouse)
        if allowed is not None:
            stmt = stmt.where(Warehouse.id.in_(allowed))
            count_stmt = count_stmt.where(Warehouse.id.in_(allowed))

        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(Warehouse.code.asc())
                    .offset(params.offset)
                    .limit(params.limit)
                )
            ).all()
        )
        return items, total

    async def get_location(self, user: User, location_id: UUID) -> Location:
        loc = await self.db.get(Location, location_id)
        if not loc:
            raise AppException.not_found("Location not found")
        allowed = await self._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, loc.warehouse_id)
        return loc

    async def create_location(self, user: User, data: LocationCreate) -> Location:
        if data.warehouse_id is None:
            raise AppException.bad_request("warehouse_id is required")

        allowed = await self._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, data.warehouse_id)

        wh = await self.db.get(Warehouse, data.warehouse_id)
        if not wh:
            raise AppException.not_found("Warehouse not found")

        if data.parent_id is not None:
            parent = await self.db.get(Location, data.parent_id)
            if parent is None:
                raise AppException.not_found("Parent location not found")
            if parent.warehouse_id != data.warehouse_id:
                raise AppException.bad_request("Parent location must belong to the same warehouse")

        code = data.code.strip().upper()
        dup = await self.db.scalar(
            select(Location).where(
                Location.warehouse_id == data.warehouse_id,
                Location.code == code,
            )
        )
        if dup:
            raise AppException.conflict(
                f"Location code '{code}' already exists in this warehouse"
            )

        loc = Location(
            warehouse_id=data.warehouse_id,
            parent_id=data.parent_id,
            code=code,
            name=(data.name or code).strip(),
            barcode=data.barcode.strip() if data.barcode else None,
            zone_type=data.zone_type.value,
            can_store_inventory=data.can_store_inventory,
            max_capacity=data.max_capacity,
        )
        self.db.add(loc)
        await self.db.flush()
        record_audit(
            self.db,
            actor_id=user.id,
            action="LOCATION_CREATED",
            entity_type="Location",
            entity_id=loc.id,
            details=f"code={code}, zone={loc.zone_type}",
        )
        return loc

    async def update_location(
        self, user: User, location_id: UUID, data: LocationUpdate
    ) -> Location:
        loc = await self.get_location(user, location_id)

        if data.parent_id is not None and data.parent_id != loc.parent_id:
            if data.parent_id == loc.id:
                raise AppException.bad_request("Location cannot be its own parent")
            parent = await self.db.get(Location, data.parent_id)
            if parent is None:
                raise AppException.not_found("Parent location not found")
            if parent.warehouse_id != loc.warehouse_id:
                raise AppException.bad_request("Parent location must belong to the same warehouse")
            # Prevent cycle: parent cannot be a descendant
            if await self._is_descendant(loc.id, data.parent_id):
                raise AppException.bad_request("Cannot set parent to a descendant location")
            loc.parent_id = data.parent_id

        if data.name is not None:
            loc.name = data.name.strip()
        if data.barcode is not None:
            loc.barcode = data.barcode.strip() or None
        if data.zone_type is not None:
            loc.zone_type = data.zone_type.value
        if data.can_store_inventory is not None:
            loc.can_store_inventory = data.can_store_inventory
        if data.max_capacity is not None:
            loc.max_capacity = data.max_capacity
        if data.is_active is not None:
            loc.is_active = data.is_active

        record_audit(
            self.db,
            actor_id=user.id,
            action="LOCATION_UPDATED",
            entity_type="Location",
            entity_id=loc.id,
        )
        await self.db.flush()
        return loc

    async def _is_descendant(self, ancestor_id: UUID, node_id: UUID) -> bool:
        """True if node_id is under ancestor_id in the tree."""
        current = await self.db.get(Location, node_id)
        seen: set[UUID] = set()
        while current is not None and current.parent_id is not None:
            if current.parent_id == ancestor_id:
                return True
            if current.parent_id in seen:
                break
            seen.add(current.parent_id)
            current = await self.db.get(Location, current.parent_id)
        return False

    async def list_locations(
        self,
        user: User,
        params: PageParams,
        warehouse_id: UUID | None = None,
        zone_type: str | None = None,
        parent_id: UUID | None = None,
    ) -> tuple[list[Location], int]:
        allowed_ids = await self._user_warehouse_ids(user)
        filter_ids = resolve_warehouse_filter(user.role, allowed_ids, warehouse_id)
        if filter_ids is not None and not filter_ids:
            return [], 0

        stmt = select(Location)
        count_stmt = select(func.count()).select_from(Location)
        if filter_ids is not None:
            stmt = stmt.where(Location.warehouse_id.in_(filter_ids))
            count_stmt = count_stmt.where(Location.warehouse_id.in_(filter_ids))
        if zone_type is not None:
            stmt = stmt.where(Location.zone_type == zone_type.upper())
            count_stmt = count_stmt.where(Location.zone_type == zone_type.upper())
        if parent_id is not None:
            stmt = stmt.where(Location.parent_id == parent_id)
            count_stmt = count_stmt.where(Location.parent_id == parent_id)

        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(Location.code.asc())
                    .offset(params.offset)
                    .limit(params.limit)
                )
            ).all()
        )
        return items, total

    async def parent_code_map(self, locations: list[Location]) -> dict[UUID, str]:
        parent_ids = {loc.parent_id for loc in locations if loc.parent_id}
        if not parent_ids:
            return {}
        rows = (
            await self.db.scalars(select(Location).where(Location.id.in_(parent_ids)))
        ).all()
        return {p.id: p.code for p in rows}

    async def location_tree(
        self, user: User, warehouse_id: UUID, active_only: bool = True
    ) -> list[LocationTreeNode]:
        await self.get_warehouse(user, warehouse_id)

        stmt = select(Location).where(Location.warehouse_id == warehouse_id)
        if active_only:
            stmt = stmt.where(Location.is_active.is_(True))
        locs = list((await self.db.scalars(stmt.order_by(Location.code.asc()))).all())

        nodes: dict[UUID, LocationTreeNode] = {
            loc.id: LocationTreeNode(
                id=loc.id,
                code=loc.code,
                name=loc.name,
                zone_type=loc.zone_type,
                parent_id=loc.parent_id,
                can_store_inventory=loc.can_store_inventory,
                is_active=loc.is_active,
                children=[],
            )
            for loc in locs
        }
        roots: list[LocationTreeNode] = []
        for loc in locs:
            node = nodes[loc.id]
            if loc.parent_id and loc.parent_id in nodes:
                nodes[loc.parent_id].children.append(node)
            else:
                roots.append(node)
        return roots
