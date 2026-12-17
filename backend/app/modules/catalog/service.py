from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.catalog.models import Category, Lot, Product, ProductUom, Uom
from app.modules.catalog.schemas import (
    BarcodeLookupRead,
    CategoryCreate,
    CategoryRead,
    CategoryUpdate,
    LotCreate,
    LotRead,
    ProductCreate,
    ProductDetailRead,
    ProductRead,
    ProductUomCreate,
    ProductUomRead,
    ProductUomUpdate,
    ProductUpdate,
    UomCreate,
    UomRead,
)


async def list_categories(
    db: AsyncSession,
    params: PageParams,
    *,
    search: str | None = None,
    is_active: bool | None = None,
) -> Page[CategoryRead]:
    stmt = select(Category)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(Category.code.ilike(term) | Category.name.ilike(term))
    if is_active is not None:
        stmt = stmt.where(Category.is_active == is_active)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Category.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([CategoryRead.model_validate(r) for r in rows], total, params)


async def create_category(db: AsyncSession, data: CategoryCreate, actor_id: int) -> Category:
    if (
        await db.execute(select(Category.id).where(Category.code == data.code))
    ).scalar_one_or_none() is not None:
        raise ConflictError(f"Category code '{data.code}' already exists")
    cat = Category(code=data.code, name=data.name.strip(), description=data.description)
    db.add(cat)
    await db.flush()
    await record_audit(
        db, actor_id=actor_id, entity_type="category", entity_id=cat.id, action="CREATE"
    )
    await db.refresh(cat)
    return cat


async def update_category(
    db: AsyncSession, category_id: int, data: CategoryUpdate, actor_id: int
) -> Category:
    cat = await db.get(Category, category_id)
    if cat is None:
        raise NotFoundError(f"Category {category_id} not found")
    for field in ("name", "description", "is_active"):
        val = getattr(data, field)
        if val is not None:
            setattr(cat, field, val)
    await db.flush()
    await record_audit(
        db, actor_id=actor_id, entity_type="category", entity_id=cat.id, action="UPDATE"
    )
    await db.refresh(cat)
    return cat


async def list_uoms(db: AsyncSession) -> list[UomRead]:
    rows = (await db.execute(select(Uom).order_by(Uom.code.asc()))).scalars().all()
    return [UomRead.model_validate(r) for r in rows]


async def create_uom(db: AsyncSession, data: UomCreate, actor_id: int) -> Uom:
    if await db.get(Uom, data.code) is not None:
        raise ConflictError(f"UOM '{data.code}' already exists")
    uom = Uom(code=data.code, name=data.name.strip(), decimals=data.decimals)
    db.add(uom)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="uom",
        entity_id=None,
        action="CREATE",
        details={"code": uom.code},
    )
    await db.refresh(uom)
    return uom


async def list_products(
    db: AsyncSession,
    params: PageParams,
    *,
    search: str | None = None,
    category_id: int | None = None,
    requires_lot: bool | None = None,
    requires_qc: bool | None = None,
    is_active: bool | None = None,
) -> Page[ProductRead]:
    stmt = select(Product)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(Product.sku.ilike(term) | Product.name.ilike(term))
    if category_id is not None:
        stmt = stmt.where(Product.category_id == category_id)
    if requires_lot is not None:
        stmt = stmt.where(Product.requires_lot == requires_lot)
    if requires_qc is not None:
        stmt = stmt.where(Product.requires_qc == requires_qc)
    if is_active is not None:
        stmt = stmt.where(Product.is_active == is_active)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Product.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([ProductRead.model_validate(r) for r in rows], total, params)


async def get_product(db: AsyncSession, product_id: int) -> Product:
    prod = await db.get(Product, product_id)
    if prod is None:
        raise NotFoundError(f"Product {product_id} not found")
    return prod


async def get_product_detail(db: AsyncSession, product_id: int) -> ProductDetailRead:
    prod = await get_product(db, product_id)
    uoms = (
        (
            await db.execute(
                select(ProductUom)
                .where(ProductUom.product_id == product_id)
                .order_by(ProductUom.base_qty.asc())
            )
        )
        .scalars()
        .all()
    )
    base = ProductRead.model_validate(prod)
    return ProductDetailRead(
        **base.model_dump(),
        uoms=[ProductUomRead.model_validate(u) for u in uoms],
    )


async def _ensure_barcode_free(db: AsyncSession, barcode: str | None) -> None:
    if barcode is None:
        return
    dup = (
        await db.execute(select(ProductUom.product_id).where(ProductUom.barcode == barcode))
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Barcode '{barcode}' is already assigned")


async def create_product(db: AsyncSession, data: ProductCreate, actor_id: int) -> ProductDetailRead:
    if (
        await db.execute(select(Product.id).where(Product.sku == data.sku))
    ).scalar_one_or_none() is not None:
        raise ConflictError(f"Product SKU '{data.sku}' already exists")
    if data.category_id is not None and await db.get(Category, data.category_id) is None:
        raise NotFoundError(f"Category {data.category_id} not found")
    if await db.get(Uom, data.base_uom) is None:
        raise NotFoundError(f"Base UOM '{data.base_uom}' not found")

    await _ensure_barcode_free(db, data.base_barcode)

    prod = Product(
        category_id=data.category_id,
        sku=data.sku,
        name=data.name.strip(),
        description=data.description,
        base_uom=data.base_uom,
        unit_price=data.unit_price,
        cost_price=data.cost_price,
        requires_lot=data.requires_lot,
        requires_expiry=data.requires_expiry,
        requires_qc=data.requires_qc,
    )
    db.add(prod)
    await db.flush()

    db.add(
        ProductUom(
            product_id=prod.id,
            uom_code=data.base_uom,
            base_qty=Decimal("1"),
            barcode=data.base_barcode,
            weight_kg=data.base_weight_kg,
        )
    )
    for extra in data.additional_uoms:
        if extra.uom_code == data.base_uom:
            raise BadRequestError("Additional UOM cannot duplicate base_uom")
        if await db.get(Uom, extra.uom_code) is None:
            raise NotFoundError(f"UOM '{extra.uom_code}' not found")
        await _ensure_barcode_free(db, extra.barcode)
        db.add(
            ProductUom(
                product_id=prod.id,
                uom_code=extra.uom_code,
                base_qty=extra.base_qty,
                barcode=extra.barcode,
                weight_kg=extra.weight_kg,
            )
        )

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="product",
        entity_id=prod.id,
        action="CREATE",
        details={"sku": prod.sku},
    )
    return await get_product_detail(db, prod.id)


async def update_product(
    db: AsyncSession, product_id: int, data: ProductUpdate, actor_id: int
) -> Product:
    prod = await get_product(db, product_id)
    if data.category_id is not None and await db.get(Category, data.category_id) is None:
        raise NotFoundError(f"Category {data.category_id} not found")

    new_req_lot = data.requires_lot if data.requires_lot is not None else prod.requires_lot
    new_req_exp = data.requires_expiry if data.requires_expiry is not None else prod.requires_expiry
    if new_req_exp and not new_req_lot:
        raise BadRequestError("requires_expiry requires requires_lot=True")

    for field in (
        "category_id",
        "name",
        "description",
        "unit_price",
        "cost_price",
        "requires_lot",
        "requires_expiry",
        "requires_qc",
        "is_active",
    ):
        val = getattr(data, field)
        if val is not None:
            setattr(prod, field, val)

    await db.flush()
    await record_audit(
        db, actor_id=actor_id, entity_type="product", entity_id=prod.id, action="UPDATE"
    )
    await db.refresh(prod)
    return prod


async def add_product_uom(
    db: AsyncSession, product_id: int, data: ProductUomCreate, actor_id: int
) -> ProductUom:
    await get_product(db, product_id)
    if await db.get(Uom, data.uom_code) is None:
        raise NotFoundError(f"UOM '{data.uom_code}' not found")
    existing = await db.get(ProductUom, (product_id, data.uom_code))
    if existing is not None:
        raise ConflictError(f"UOM '{data.uom_code}' already configured for product {product_id}")
    await _ensure_barcode_free(db, data.barcode)

    pu = ProductUom(
        product_id=product_id,
        uom_code=data.uom_code,
        base_qty=data.base_qty,
        barcode=data.barcode,
        weight_kg=data.weight_kg,
    )
    db.add(pu)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="product_uom",
        entity_id=product_id,
        action="CREATE",
        details={"uom_code": data.uom_code, "base_qty": str(data.base_qty)},
    )
    await db.refresh(pu)
    return pu


async def update_product_uom(
    db: AsyncSession, product_id: int, uom_code: str, data: ProductUomUpdate, actor_id: int
) -> ProductUom:
    prod = await get_product(db, product_id)
    pu = await db.get(ProductUom, (product_id, uom_code.upper()))
    if pu is None:
        raise NotFoundError(f"Product UOM '{uom_code}' not found")
    if data.base_qty is not None:
        if pu.uom_code == prod.base_uom and data.base_qty != Decimal("1"):
            raise BadRequestError("Base UOM must have base_qty = 1")
        pu.base_qty = data.base_qty
    if data.barcode is not None and data.barcode != pu.barcode:
        await _ensure_barcode_free(db, data.barcode)
        pu.barcode = data.barcode
    if data.weight_kg is not None:
        pu.weight_kg = data.weight_kg

    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="product_uom",
        entity_id=product_id,
        action="UPDATE",
        details={"uom_code": pu.uom_code},
    )
    await db.refresh(pu)
    return pu


async def delete_product_uom(
    db: AsyncSession, product_id: int, uom_code: str, actor_id: int
) -> None:
    prod = await get_product(db, product_id)
    code = uom_code.upper()
    if code == prod.base_uom:
        raise BadRequestError("Cannot delete product base UOM")
    pu = await db.get(ProductUom, (product_id, code))
    if pu is None:
        raise NotFoundError(f"Product UOM '{code}' not found")
    await db.delete(pu)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="product_uom",
        entity_id=product_id,
        action="DELETE",
        details={"uom_code": code},
    )


async def lookup_by_barcode(db: AsyncSession, barcode: str) -> BarcodeLookupRead:
    row = (
        await db.execute(
            select(ProductUom, Product)
            .join(Product, Product.id == ProductUom.product_id)
            .where(ProductUom.barcode == barcode.strip())
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError(f"Barcode '{barcode}' not found")
    pu, prod = row
    return BarcodeLookupRead(
        product=ProductRead.model_validate(prod),
        uom_code=pu.uom_code,
        base_qty=pu.base_qty,
        barcode=pu.barcode or barcode,
    )


async def convert_to_base_qty(
    db: AsyncSession, product_id: int, qty: Decimal, uom_code: str | None
) -> Decimal:
    if uom_code is None:
        return qty
    pu = await db.get(ProductUom, (product_id, uom_code.strip().upper()))
    if pu is None:
        raise BadRequestError(f"UOM '{uom_code}' is not configured for product {product_id}")
    return qty * pu.base_qty


async def list_lots(
    db: AsyncSession,
    params: PageParams,
    *,
    product_id: int | None = None,
    supplier_id: int | None = None,
    expiring_before: date | None = None,
    search: str | None = None,
) -> Page[LotRead]:
    stmt = select(Lot)
    if product_id is not None:
        stmt = stmt.where(Lot.product_id == product_id)
    if supplier_id is not None:
        stmt = stmt.where(Lot.supplier_id == supplier_id)
    if expiring_before is not None:
        stmt = stmt.where(Lot.expiry_date.is_not(None), Lot.expiry_date <= expiring_before)
    if search:
        stmt = stmt.where(Lot.lot_number.ilike(f"%{search.strip()}%"))

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (await db.execute(stmt.order_by(Lot.id.desc()).offset(params.offset).limit(params.limit)))
        .scalars()
        .all()
    )
    return paginate([LotRead.model_validate(r) for r in rows], total, params)


async def create_lot(db: AsyncSession, data: LotCreate, actor_id: int) -> Lot:
    await get_product(db, data.product_id)
    dup = (
        await db.execute(
            select(Lot.id).where(
                Lot.product_id == data.product_id, Lot.lot_number == data.lot_number
            )
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise ConflictError(f"Lot '{data.lot_number}' already exists for product {data.product_id}")
    lot = Lot(
        product_id=data.product_id,
        lot_number=data.lot_number,
        supplier_id=data.supplier_id,
        manufactured_date=data.manufactured_date,
        expiry_date=data.expiry_date,
    )
    db.add(lot)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="lot",
        entity_id=lot.id,
        action="CREATE",
        details={"product_id": lot.product_id, "lot_number": lot.lot_number},
    )
    await db.refresh(lot)
    return lot


async def find_or_create_lot(
    db: AsyncSession,
    *,
    product_id: int,
    lot_number: str,
    supplier_id: int | None,
    manufactured_date: date | None,
    expiry_date: date | None,
) -> Lot:
    existing = (
        await db.execute(
            select(Lot).where(Lot.product_id == product_id, Lot.lot_number == lot_number.strip())
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    if (
        expiry_date is not None
        and manufactured_date is not None
        and expiry_date < manufactured_date
    ):
        raise BadRequestError("expiry_date must be >= manufactured_date")

    lot = Lot(
        product_id=product_id,
        lot_number=lot_number.strip(),
        supplier_id=supplier_id,
        manufactured_date=manufactured_date,
        expiry_date=expiry_date,
    )
    db.add(lot)
    await db.flush()
    return lot


async def get_lot(db: AsyncSession, lot_id: int) -> Lot:
    lot = await db.get(Lot, lot_id)
    if lot is None:
        raise NotFoundError(f"Lot {lot_id} not found")
    return lot
