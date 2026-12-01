from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.model import AuditLog


def record_audit(
    db: AsyncSession,
    *,
    actor_id: UUID | None,
    action: str,
    entity_type: str,
    entity_id: str | UUID,
    details: str | None = None,
) -> None:
    """Append an audit row. Caller owns the transaction (flush/commit)."""
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details,
        )
    )
