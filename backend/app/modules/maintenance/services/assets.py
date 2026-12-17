from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.auth.models import UserWarehouseRole
from app.modules.maintenance.models import Asset, AssetAssignment, MaintenanceOrder
from app.modules.maintenance.schemas import (
    AssetAssignmentRead,
    AssetCreate,
    AssetDetailRead,
    AssetRead,
    AssetStatusChangeRequest,
    AssetUpdate,
)
from app.security.rbac import Permission, Principal, has_warehouse_permission


async def get_asset(
    db: AsyncSession, warehouse_id: int, asset_id: int, *, lock: bool = False
) -> Asset:
    stmt = select(Asset).where(Asset.warehouse_id == warehouse_id, Asset.id == asset_id)
    if lock:
        stmt = stmt.with_for_update()
    asset = (await db.execute(stmt)).scalar_one_or_none()
    if asset is None:
        raise NotFoundError(f"Asset {asset_id} not found")
    return asset


async def list_assets(
    db: AsyncSession,
    warehouse_id: int,
    params: PageParams,
    *,
    asset_type: str | None = None,
    status: str | None = None,
    search: str | None = None,
) -> Page[AssetRead]:
    stmt = select(Asset).where(Asset.warehouse_id == warehouse_id)
    if asset_type is not None:
        stmt = stmt.where(Asset.asset_type == asset_type)
    if status is not None:
        stmt = stmt.where(Asset.status == status)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Asset.code.ilike(term),
                Asset.name.ilike(term),
                Asset.license_plate.ilike(term),
            )
        )

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Asset.code.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([AssetRead.model_validate(r) for r in rows], total, params)


async def get_asset_detail(db: AsyncSession, warehouse_id: int, asset_id: int) -> AssetDetailRead:
    asset = await get_asset(db, warehouse_id, asset_id)
    active = (
        await db.execute(
            select(AssetAssignment).where(
                AssetAssignment.warehouse_id == warehouse_id,
                AssetAssignment.asset_id == asset.id,
                AssetAssignment.released_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    base = AssetRead.model_validate(asset)
    return AssetDetailRead(
        **base.model_dump(),
        active_assignment=AssetAssignmentRead.model_validate(active) if active else None,
    )


async def create_asset(
    db: AsyncSession, warehouse_id: int, data: AssetCreate, actor_id: int
) -> AssetDetailRead:
    if data.asset_type == "VEHICLE" and not (data.license_plate and data.license_plate.strip()):
        raise BadRequestError("license_plate is required for VEHICLE assets")

    dup = (
        await db.execute(
            select(Asset.id).where(Asset.warehouse_id == warehouse_id, Asset.code == data.code)
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Asset code '{data.code}' already exists in this warehouse")

    if data.license_plate:
        plate_dup = (
            await db.execute(select(Asset.id).where(Asset.license_plate == data.license_plate))
        ).scalar_one_or_none()
        if plate_dup is not None:
            raise ConflictError(f"License plate '{data.license_plate}' already exists")

    asset = Asset(
        warehouse_id=warehouse_id,
        code=data.code.strip(),
        name=data.name.strip(),
        asset_type=data.asset_type,
        serial_number=data.serial_number,
        license_plate=data.license_plate.strip() if data.license_plate else None,
        capacity_kg=data.capacity_kg,
        status="AVAILABLE",
        commissioned_on=data.commissioned_on,
        note=data.note,
    )
    db.add(asset)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="asset",
        entity_id=asset.id,
        action="CREATE",
        warehouse_id=warehouse_id,
        to_status="AVAILABLE",
    )
    return await get_asset_detail(db, warehouse_id, asset.id)


async def update_asset(
    db: AsyncSession, warehouse_id: int, asset_id: int, data: AssetUpdate, actor_id: int
) -> AssetDetailRead:
    asset = await get_asset(db, warehouse_id, asset_id, lock=True)
    if asset.status == "RETIRED":
        raise ConflictError("Cannot update a RETIRED asset")

    if data.name is not None:
        asset.name = data.name.strip()
    if data.serial_number is not None:
        asset.serial_number = data.serial_number
    if data.license_plate is not None:
        if asset.asset_type == "VEHICLE" and not data.license_plate.strip():
            raise BadRequestError("license_plate cannot be empty for VEHICLE")
        asset.license_plate = data.license_plate.strip()
    if data.capacity_kg is not None:
        asset.capacity_kg = data.capacity_kg
    if data.commissioned_on is not None:
        asset.commissioned_on = data.commissioned_on
    if data.note is not None:
        asset.note = data.note

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="asset",
        entity_id=asset.id,
        action="UPDATE",
        warehouse_id=warehouse_id,
    )
    return await get_asset_detail(db, warehouse_id, asset.id)


async def change_asset_status(
    db: AsyncSession,
    warehouse_id: int,
    asset_id: int,
    data: AssetStatusChangeRequest,
    actor_id: int,
) -> AssetDetailRead:
    asset = await get_asset(db, warehouse_id, asset_id, lock=True)
    if asset.status == "RETIRED":
        raise ConflictError("RETIRED asset status is terminal")
    if asset.status == "IN_MAINTENANCE" and data.status != "RETIRED":
        raise ConflictError("Asset is IN_MAINTENANCE; close active maintenance order first")

    if data.status == "RETIRED":
        active_assign = (
            await db.execute(
                select(AssetAssignment.id).where(
                    AssetAssignment.asset_id == asset.id,
                    AssetAssignment.released_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if active_assign is not None:
            raise ConflictError("Release active asset assignment before retiring")
        open_mo = (
            await db.execute(
                select(MaintenanceOrder.id).where(
                    MaintenanceOrder.asset_id == asset.id,
                    MaintenanceOrder.status.notin_(("CLOSED", "REJECTED", "CANCELLED")),
                )
            )
        ).scalar_one_or_none()
        if open_mo is not None:
            raise ConflictError("Close or cancel open maintenance orders before retiring")

    prev = asset.status
    asset.status = data.status
    if data.note is not None:
        asset.note = data.note
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="asset",
        entity_id=asset.id,
        action="STATUS_CHANGE",
        warehouse_id=warehouse_id,
        from_status=prev,
        to_status=data.status,
    )
    return await get_asset_detail(db, warehouse_id, asset.id)


async def list_asset_assignments(
    db: AsyncSession, warehouse_id: int, asset_id: int
) -> list[AssetAssignmentRead]:
    await get_asset(db, warehouse_id, asset_id)
    rows = (
        (
            await db.execute(
                select(AssetAssignment)
                .where(
                    AssetAssignment.warehouse_id == warehouse_id,
                    AssetAssignment.asset_id == asset_id,
                )
                .order_by(AssetAssignment.assigned_at.desc(), AssetAssignment.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return [AssetAssignmentRead.model_validate(r) for r in rows]


async def assign_asset(
    db: AsyncSession, warehouse_id: int, asset_id: int, user_id: int, actor_id: int
) -> AssetAssignmentRead:
    asset = await get_asset(db, warehouse_id, asset_id, lock=True)
    if asset.status != "AVAILABLE":
        raise ConflictError(f"Asset is not AVAILABLE (status={asset.status})")

    has_access = (
        await db.execute(
            select(UserWarehouseRole.user_id)
            .where(
                UserWarehouseRole.user_id == user_id,
                UserWarehouseRole.warehouse_id == warehouse_id,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if has_access is None:
        raise BadRequestError("Target user has no role in this warehouse")

    existing = (
        await db.execute(
            select(AssetAssignment.id).where(
                AssetAssignment.asset_id == asset.id,
                AssetAssignment.released_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("Asset is already assigned to another user")

    assign = AssetAssignment(
        warehouse_id=warehouse_id,
        asset_id=asset.id,
        user_id=user_id,
        assigned_by=actor_id,
        assigned_at=datetime.now(UTC),
    )
    db.add(assign)
    await db.flush()
    await db.refresh(assign)
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="asset",
        entity_id=asset.id,
        action="ASSIGN",
        warehouse_id=warehouse_id,
        details={"user_id": user_id},
    )
    return AssetAssignmentRead.model_validate(assign)


async def release_asset(
    db: AsyncSession, warehouse_id: int, asset_id: int, principal: Principal
) -> AssetAssignmentRead:
    await get_asset(db, warehouse_id, asset_id, lock=True)
    active = (
        await db.execute(
            select(AssetAssignment)
            .where(
                AssetAssignment.warehouse_id == warehouse_id,
                AssetAssignment.asset_id == asset_id,
                AssetAssignment.released_at.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if active is None:
        raise ConflictError("Asset has no active assignment")

    if active.user_id != principal.id and not has_warehouse_permission(
        principal, warehouse_id, Permission.MAINTENANCE_VERIFY
    ):
        raise ForbiddenError("Only the assignee or supervisor/manager can release this asset")

    active.released_at = datetime.now(UTC)
    await db.flush()
    await db.refresh(active)
    await record_audit(
        db,
        actor_id=principal.id,
        entity_type="asset",
        entity_id=asset_id,
        action="RELEASE",
        warehouse_id=warehouse_id,
        details={"user_id": active.user_id},
    )
    return AssetAssignmentRead.model_validate(active)
