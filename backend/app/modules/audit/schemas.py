from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    warehouse_id: int | None
    actor_id: int
    entity_type: str
    entity_id: int | None
    action: str
    from_status: str | None
    to_status: str | None
    details: dict[str, Any] | None
    created_at: datetime
