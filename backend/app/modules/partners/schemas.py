from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PartnerCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=250)
    is_supplier: bool = False
    is_customer: bool = False
    is_carrier: bool = False
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    tax_id: str | None = None
    contact_name: str | None = None

    @field_validator("code")
    @classmethod
    def _norm_code(cls, v: str) -> str:
        return v.strip().upper()

    @model_validator(mode="after")
    def _check_role(self) -> "PartnerCreate":
        if not (self.is_supplier or self.is_customer or self.is_carrier):
            raise ValueError("Partner must be at least one of supplier, customer, or carrier")
        return self


class PartnerUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=250)
    is_supplier: bool | None = None
    is_customer: bool | None = None
    is_carrier: bool | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    tax_id: str | None = None
    contact_name: str | None = None
    is_active: bool | None = None


class PartnerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    is_supplier: bool
    is_customer: bool
    is_carrier: bool
    email: str | None
    phone: str | None
    address: str | None
    tax_id: str | None
    contact_name: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
