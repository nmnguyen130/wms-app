from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.modules.partners.model import PartnerType


class PartnerCreate(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=255)
    partner_type: PartnerType
    email: EmailStr | None = None
    phone: str | None = None
    address: str | None = None


class PartnerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    partner_type: PartnerType | None = None
    email: EmailStr | None = None
    phone: str | None = None
    address: str | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def at_least_one(self) -> "PartnerUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        return self


class PartnerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    code: str
    partner_type: str
    name: str
    email: str | None
    phone: str | None
    address: str | None
    is_active: bool
    created_at: datetime
