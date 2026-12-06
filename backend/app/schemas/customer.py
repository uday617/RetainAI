import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class CustomerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    external_id: str | None = Field(default=None, max_length=160)
    registered_at: datetime | None = None


class CustomerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    external_id: str | None = Field(default=None, max_length=160)
    status: str | None = Field(default=None, pattern="^(active|archived)$")
    registered_at: datetime | None = None


class CustomerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    email: EmailStr | None
    phone: str | None
    external_id: str | None
    status: str
    currency: str = "USD"
    registered_at: datetime | None
    created_at: datetime
    updated_at: datetime
    total_purchases: int = 0
    total_spent_cents: int = 0
    last_purchase_at: datetime | None = None


class CustomerPage(BaseModel):
    items: list[CustomerRead]
    total: int
    limit: int
    offset: int


class ImportErrorItem(BaseModel):
    row: int
    message: str


class CustomerImportResult(BaseModel):
    imported: int
    duplicate_rows: int
    errors: list[ImportErrorItem]
