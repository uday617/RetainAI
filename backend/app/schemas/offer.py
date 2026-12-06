import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OfferEligibility(BaseModel):
    min_transaction_cents: int | None = Field(default=None, ge=1)

    model_config = ConfigDict(extra="forbid")


class OfferCreate(BaseModel):
    campaign_id: uuid.UUID
    code: str = Field(min_length=3, max_length=40, pattern="^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    discount_type: Literal["percent", "fixed"]
    discount_value: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3, pattern="^[A-Z]{3}$")
    starts_at: datetime
    expires_at: datetime
    max_redemptions: int | None = Field(default=None, gt=0)
    max_per_customer: int = Field(default=1, ge=1, le=100)
    eligibility_rules: OfferEligibility = OfferEligibility()

    @model_validator(mode="after")
    def validate_offer(self):
        if self.expires_at <= self.starts_at:
            raise ValueError("expires_at must be after starts_at")
        if self.discount_type == "percent" and self.discount_value > 100:
            raise ValueError("percentage discount must be from 1 to 100")
        return self


class OfferRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    campaign_id: uuid.UUID
    code: str
    name: str
    description: str | None
    discount_type: str
    discount_value: int
    currency: str
    starts_at: datetime
    expires_at: datetime
    max_redemptions: int | None
    max_per_customer: int
    eligibility_rules: dict

