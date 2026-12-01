from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.pagination import PageParams
from app.modules.audit.service import record_audit
from app.modules.auth.model import User
from app.modules.catalog.model import Category, Product
from app.modules.catalog.schemas import (
    CategoryCreate,
    CategoryUpdate,
    ProductCreate,
    ProductUpdate,
)


class CatalogService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # --- Category ---
    async def get_category(self, category_id: UUID) -> Category:
        cat = await self.db.get(Category, category_id)
        if cat is None:
            raise AppException.not_found("Category not found")
        return cat

    async def create_category(self, user: User, data: CategoryCreate) -> Category:
        code = data.code.strip().upper()
        if await self.db.scalar(select(Category).where(Category.code == code)):
            raise AppException.conflict(f"Category code '{code}' already exists")
        cat = Category(code=code, name=data.name.strip(), description=data.description)
        self.db.add(cat)
        await self.db.flush()
        record_audit(
            self.db, actor_id=user.id, action="CATEGORY_CREATED",
            entity_type="Category", entity_id=cat.id, details=f"code={code}",
        )
        return cat

    async def update_category(self, user: User, category_id: UUID, data: CategoryUpdate) -> Category:
        cat = await self.get_category(category_id)
        if data.name is not None:
            cat.name = data.name.strip()
        if data.description is not None:
            cat.description = data.description
        if data.is_active is not None:
            cat.is_active = data.is_active
        record_audit(
            self.db, actor_id=user.id, action="CATEGORY_UPDATED",
            entity_type="Category", entity_id=cat.id,
        )
        await self.db.flush()
        return cat

    async def list_categories(
        self, params: PageParams, is_active: bool | None = None
    ) -> tuple[list[Category], int]:
        stmt = select(Category)
        count_stmt = select(func.count()).select_from(Category)
        if is_active is not None:
            stmt = stmt.where(Category.is_active.is_(is_active))
            count_stmt = count_stmt.where(Category.is_active.is_(is_active))
        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(Category.code.asc()).offset(params.offset).limit(params.limit)
                )
            ).all()
        )
        return items, total

    # --- Product ---
    async def get_product(self, product_id: UUID) -> Product:
        product = await self.db.get(Product, product_id)
        if product is None:
            raise AppException.not_found("Product not found")
        return product

    async def create_product(self, user: User, data: ProductCreate) -> Product:
        sku = data.sku.strip().upper()
        if await self.db.scalar(select(Product).where(Product.sku == sku)):
            raise AppException.conflict(f"SKU '{sku}' already exists")
        if data.barcode:
            if await self.db.scalar(select(Product).where(Product.barcode == data.barcode)):
                raise AppException.conflict("Barcode already exists")
        if data.category_id:
            await self.get_category(data.category_id)

        product = Product(
            sku=sku,
            barcode=data.barcode.strip() if data.barcode else None,
            name=data.name.strip(),
            description=data.description,
            category_id=data.category_id,
            uom=data.uom.strip().upper(),
            unit_price=data.unit_price,
            reorder_point=data.reorder_point,
            requires_lot=data.requires_lot,
            requires_qc=data.requires_qc,
        )
        self.db.add(product)
        await self.db.flush()
        record_audit(
            self.db, actor_id=user.id, action="PRODUCT_CREATED",
            entity_type="Product", entity_id=product.id, details=f"sku={sku}",
        )
        return product

    async def update_product(self, user: User, product_id: UUID, data: ProductUpdate) -> Product:
        product = await self.get_product(product_id)
        if data.barcode is not None:
            barcode = data.barcode.strip() or None
            if barcode:
                other = await self.db.scalar(
                    select(Product).where(Product.barcode == barcode, Product.id != product_id)
                )
                if other:
                    raise AppException.conflict("Barcode already exists")
            product.barcode = barcode
        if data.name is not None:
            product.name = data.name.strip()
        if data.description is not None:
            product.description = data.description
        if data.category_id is not None:
            if data.category_id:
                await self.get_category(data.category_id)
            product.category_id = data.category_id
        if data.uom is not None:
            product.uom = data.uom.strip().upper()
        if data.unit_price is not None:
            product.unit_price = data.unit_price
        if data.reorder_point is not None:
            product.reorder_point = data.reorder_point
        if data.requires_lot is not None:
            product.requires_lot = data.requires_lot
        if data.requires_qc is not None:
            product.requires_qc = data.requires_qc
        if data.is_active is not None:
            product.is_active = data.is_active
        record_audit(
            self.db, actor_id=user.id, action="PRODUCT_UPDATED",
            entity_type="Product", entity_id=product.id,
        )
        await self.db.flush()
        return product

    async def list_products(
        self,
        params: PageParams,
        category_id: UUID | None = None,
        is_active: bool | None = None,
        q: str | None = None,
    ) -> tuple[list[Product], int]:
        stmt = select(Product)
        count_stmt = select(func.count()).select_from(Product)
        if category_id:
            stmt = stmt.where(Product.category_id == category_id)
            count_stmt = count_stmt.where(Product.category_id == category_id)
        if is_active is not None:
            stmt = stmt.where(Product.is_active.is_(is_active))
            count_stmt = count_stmt.where(Product.is_active.is_(is_active))
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(Product.sku.ilike(like) | Product.name.ilike(like))
            count_stmt = count_stmt.where(Product.sku.ilike(like) | Product.name.ilike(like))
        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(Product.sku.asc()).offset(params.offset).limit(params.limit)
                )
            ).all()
        )
        return items, total
