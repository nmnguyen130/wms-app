from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.core.pagination import Page, PageParams, paginate
from app.modules.audit.service import record_audit
from app.modules.partners.models import Partner
from app.modules.partners.schemas import PartnerCreate, PartnerRead, PartnerUpdate


async def list_partners(
    db: AsyncSession,
    params: PageParams,
    *,
    search: str | None = None,
    is_supplier: bool | None = None,
    is_customer: bool | None = None,
    is_carrier: bool | None = None,
    is_active: bool | None = None,
) -> Page[PartnerRead]:
    stmt = select(Partner)
    if search:
        term = f"%{search.strip()}%"
        stmt = stmt.where(Partner.code.ilike(term) | Partner.name.ilike(term))
    if is_supplier is not None:
        stmt = stmt.where(Partner.is_supplier == is_supplier)
    if is_customer is not None:
        stmt = stmt.where(Partner.is_customer == is_customer)
    if is_carrier is not None:
        stmt = stmt.where(Partner.is_carrier == is_carrier)
    if is_active is not None:
        stmt = stmt.where(Partner.is_active == is_active)

    total = int((await db.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        (
            await db.execute(
                stmt.order_by(Partner.id.asc()).offset(params.offset).limit(params.limit)
            )
        )
        .scalars()
        .all()
    )
    return paginate([PartnerRead.model_validate(r) for r in rows], total, params)


async def get_partner(db: AsyncSession, partner_id: int) -> Partner:
    partner = await db.get(Partner, partner_id)
    if partner is None:
        raise NotFoundError(f"Partner {partner_id} not found")
    return partner


async def create_partner(db: AsyncSession, data: PartnerCreate, actor_id: int) -> Partner:
    if (
        await db.execute(select(Partner.id).where(Partner.code == data.code))
    ).scalar_one_or_none() is not None:
        raise ConflictError(f"Partner code '{data.code}' already exists")

    partner = Partner(
        code=data.code,
        name=data.name.strip(),
        is_supplier=data.is_supplier,
        is_customer=data.is_customer,
        is_carrier=data.is_carrier,
        email=data.email,
        phone=data.phone,
        address=data.address,
        tax_id=data.tax_id,
        contact_name=data.contact_name,
    )
    db.add(partner)
    await db.flush()
    await record_audit(
        db,
        actor_id=actor_id,
        entity_type="partner",
        entity_id=partner.id,
        action="CREATE",
        details={"code": partner.code},
    )
    await db.refresh(partner)
    return partner


async def update_partner(
    db: AsyncSession, partner_id: int, data: PartnerUpdate, actor_id: int
) -> Partner:
    partner = await get_partner(db, partner_id)
    sup = data.is_supplier if data.is_supplier is not None else partner.is_supplier
    cus = data.is_customer if data.is_customer is not None else partner.is_customer
    car = data.is_carrier if data.is_carrier is not None else partner.is_carrier
    if not (sup or cus or car):
        raise BadRequestError("Partner must be at least one of supplier, customer, or carrier")

    for field in (
        "name",
        "is_supplier",
        "is_customer",
        "is_carrier",
        "email",
        "phone",
        "address",
        "tax_id",
        "contact_name",
        "is_active",
    ):
        val = getattr(data, field)
        if val is not None:
            setattr(partner, field, val)

    await db.flush()
    await record_audit(
        db, actor_id=actor_id, entity_type="partner", entity_id=partner.id, action="UPDATE"
    )
    await db.refresh(partner)
    return partner
