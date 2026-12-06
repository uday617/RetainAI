import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


TransactionStatus = Literal["pending", "succeeded", "failed", "cancelled", "partially_refunded", "refunded"]


class TransactionCreate(BaseModel):
    customer_id: uuid.UUID
    amount_cents: int = Field(gt=0, le=100_000_000_000)
    currency: str = Field(min_length=3, max_length=3, pattern="^[A-Z]{3}$")
    status: Literal["pending", "succeeded", "failed", "cancelled"] = "succeeded"
    product_name: str | None = Field(default=None, max_length=160)
    purchase_at: datetime


class TransactionStatusUpdate(BaseModel):
    status: Literal["succeeded", "failed", "cancelled"]


class RefundCreate(BaseModel):
    amount_cents: int = Field(gt=0, le=100_000_000_000)


class TransactionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    customer_id: uuid.UUID
    amount_cents: int
    refunded_cents: int
    net_amount_cents: int = 0
    currency: str
    status: TransactionStatus
    product_name: str | None
    purchase_at: datetime
    created_at: datetime
