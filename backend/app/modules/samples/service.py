from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.pagination import PageParams
from app.modules.audit.service import record_audit
from app.modules.auth.model import User
from app.modules.inventory.model import MovementType, StockStatus
from app.modules.inventory.service import InventoryService
from app.modules.samples.model import (
    SampleLoan,
    SampleLoanStatus,
    SampleRecord,
    SampleStatus,
)
from app.modules.samples.schemas import (
    SampleCreate,
    SampleDisposeRequest,
    SampleLoanCreate,
    SampleLoanReturnRequest,
)
from app.modules.warehouses.model import Location
from app.security.permissions import enforce_warehouse_scope


class SampleService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.inv = InventoryService(db)

    async def get(self, user: User, sample_id: UUID) -> SampleRecord:
        sample = await self.db.get(SampleRecord, sample_id)
        if sample is None:
            raise AppException.not_found("Sample not found")
        allowed = await self.inv._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, sample.warehouse_id)
        return sample

    async def create(self, user: User, data: SampleCreate) -> SampleRecord:
        allowed = await self.inv._user_warehouse_ids(user)
        enforce_warehouse_scope(user.role, allowed, data.warehouse_id)

        vault = await self.db.get(Location, data.vault_location_id)
        if vault is None or vault.warehouse_id != data.warehouse_id:
            raise AppException.bad_request("Vault location must belong to warehouse")

        if data.source_location_id:
            await self.inv.post_movement(
                user,
                location_id=data.source_location_id,
                product_id=data.product_id,
                lot_id=data.lot_id,
                qty_change=-data.initial_qty,
                movement_type=MovementType.ADJUSTMENT.value,
                reference_type="SAMPLE",
                reference_code="DRAW",
                status=StockStatus.AVAILABLE.value,
                note="Draw to sample vault",
            )

        code = f"SMP-{uuid4().hex[:10].upper()}"
        sample = SampleRecord(
            sample_code=code,
            warehouse_id=data.warehouse_id,
            vault_location_id=data.vault_location_id,
            product_id=data.product_id,
            lot_id=data.lot_id,
            category=data.category.value,
            initial_qty=data.initial_qty,
            available_qty=data.initial_qty,
            expiry_date=data.expiry_date,
            custodian_id=user.id,
        )
        self.db.add(sample)
        await self.db.flush()
        record_audit(
            self.db, actor_id=user.id, action="SAMPLE_CREATED",
            entity_type="Sample", entity_id=sample.id, details=code,
        )
        return sample

    async def list(
        self,
        user: User,
        params: PageParams,
        warehouse_id: UUID | None = None,
        status: str | None = None,
    ) -> tuple[list[SampleRecord], int]:
        allowed = await self.inv._user_warehouse_ids(user)
        stmt = select(SampleRecord)
        count_stmt = select(func.count()).select_from(SampleRecord)
        if allowed is not None:
            if not allowed:
                return [], 0
            stmt = stmt.where(SampleRecord.warehouse_id.in_(allowed))
            count_stmt = count_stmt.where(SampleRecord.warehouse_id.in_(allowed))
        if warehouse_id:
            enforce_warehouse_scope(user.role, allowed, warehouse_id)
            stmt = stmt.where(SampleRecord.warehouse_id == warehouse_id)
            count_stmt = count_stmt.where(SampleRecord.warehouse_id == warehouse_id)
        if status:
            stmt = stmt.where(SampleRecord.status == status.upper())
            count_stmt = count_stmt.where(SampleRecord.status == status.upper())
        total = await self.db.scalar(count_stmt) or 0
        items = list(
            (
                await self.db.scalars(
                    stmt.order_by(SampleRecord.created_at.desc())
                    .offset(params.offset)
                    .limit(params.limit)
                )
            ).all()
        )
        return items, total

    async def checkout(self, user: User, sample_id: UUID, data: SampleLoanCreate) -> SampleLoan:
        sample = await self.get(user, sample_id)
        if sample.status != SampleStatus.ACTIVE.value:
            raise AppException.conflict(f"Sample status is {sample.status}")
        if data.loan_qty > sample.available_qty:
            raise AppException.conflict("Insufficient available sample qty")

        borrower = data.borrower_id or user.id
        loan = SampleLoan(
            loan_code=f"SLN-{uuid4().hex[:10].upper()}",
            sample_id=sample.id,
            borrower_id=borrower,
            issued_by=user.id,
            purpose=data.purpose.strip(),
            loan_qty=data.loan_qty,
            due_at=datetime.now(UTC) + timedelta(days=data.due_days),
        )
        sample.available_qty -= data.loan_qty
        sample.loaned_qty += data.loan_qty
        self.db.add(loan)
        await self.db.flush()
        return loan

    async def return_loan(
        self, user: User, loan_id: UUID, data: SampleLoanReturnRequest
    ) -> SampleLoan:
        loan = await self.db.get(SampleLoan, loan_id)
        if loan is None:
            raise AppException.not_found("Loan not found")
        if loan.status != SampleLoanStatus.CHECKED_OUT.value:
            raise AppException.conflict(f"Loan status is {loan.status}")
        if data.returned_qty + data.consumed_qty != loan.loan_qty:
            raise AppException.bad_request("returned + consumed must equal loan_qty")

        sample = await self.get(user, loan.sample_id)
        loan.returned_qty = data.returned_qty
        loan.consumed_qty = data.consumed_qty
        loan.return_note = data.return_note
        loan.returned_at = datetime.now(UTC)
        loan.status = (
            SampleLoanStatus.CONSUMED.value
            if data.consumed_qty == loan.loan_qty
            else SampleLoanStatus.RETURNED.value
        )
        sample.loaned_qty -= loan.loan_qty
        sample.available_qty += data.returned_qty
        await self.db.flush()
        return loan

    async def dispose(self, user: User, sample_id: UUID, data: SampleDisposeRequest) -> SampleRecord:
        sample = await self.get(user, sample_id)
        if sample.loaned_qty > 0:
            raise AppException.conflict("Cannot dispose while loans are outstanding")
        sample.status = SampleStatus.DISPOSED.value
        sample.available_qty = Decimal("0")
        sample.disposal_reason = data.reason.strip()
        record_audit(
            self.db, actor_id=user.id, action="SAMPLE_DISPOSED",
            entity_type="Sample", entity_id=sample.id, details=data.reason,
        )
        await self.db.flush()
        return sample
