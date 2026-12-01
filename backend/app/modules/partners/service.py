from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.pagination import PageParams
from app.modules.audit.service import record_audit
from app.modules.auth.model import User
from app.modules.partners.model import Partner
from app.modules.partners.schemas import PartnerCreate, PartnerUpdate


class PartnerService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, partner_id: UUID) -> Partner:
        partner = await self.db.get(Partner, partner_id)
        if partner is None:
            raise AppException.not_found("Partner not found")
        return partner

    async def create(self, user: User, data: PartnerCreate) -> Partner:
        code = data.code.strip().upper()
        if await self.db.scalar(select(Partner).where(Partner.code == code)):
            raise AppException.conflict(f"Partner code '{code}' already exists")

        partner = Partner(
            code=code,
            name=data.name.strip(),
            partner_type=data.partner_type.value,
            email=str(data.email) if data.email else None,
            phone=data.phone.strip() if data.phone else None,
            address=data.address,
        )
        self.db.add(partner)
        await self.db.flush()
        record_audit(
            self.db,
            actor_id=user.id,
            action="PARTNER_CREATED",
            entity_type="Partner",
            entity_id=partner.id,
            details=f"code={code}",
        )
        return partner

    async def list(
        self,
        params: PageParams,
        partner_type: str | None = None,
        is_active: bool | None = None,
    ) -> tuple[list[Partner], int]:
        stmt = select(Partner)
        count_stmt = select(func.count()).select_from(Partner)
        if partner_type:
            stmt = stmt.where(Partner.partner_type == partner_type.upper())
            count_stmt = count_stmt.where(Partner.partner_type == partner_type.upper())
        if is_active is not None:
            stmt = stmt.where(Partner.is_active.is_(is_active))
            count_stmt = count_stmt.where(Partner.is_active.is_(is_active))

        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(Partner.code.asc()).offset(params.offset).limit(params.limit)
                )
            ).all()
        )
        return items, total

    async def update(self, user: User, partner_id: UUID, data: PartnerUpdate) -> Partner:
        partner = await self.get(partner_id)
        if data.name is not None:
            partner.name = data.name.strip()
        if data.partner_type is not None:
            partner.partner_type = data.partner_type.value
        if data.email is not None:
            partner.email = str(data.email)
        if data.phone is not None:
            partner.phone = data.phone.strip() or None
        if data.address is not None:
            partner.address = data.address
        if data.is_active is not None:
            partner.is_active = data.is_active
        record_audit(
            self.db,
            actor_id=user.id,
            action="PARTNER_UPDATED",
            entity_type="Partner",
            entity_id=partner.id,
        )
        await self.db.flush()
        return partner

    async def delete(self, user: User, partner_id: UUID) -> None:
        partner = await self.get(partner_id)
        partner.is_active = False
        record_audit(
            self.db,
            actor_id=user.id,
            action="PARTNER_DEACTIVATED",
            entity_type="Partner",
            entity_id=partner.id,
        )
        await self.db.flush()
