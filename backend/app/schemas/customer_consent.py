import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class MarketingConsentRead(BaseModel):
    customer_id: uuid.UUID
    channel: str = "email"
    purpose: str = "marketing"
    consent_status: str
    consented_at: datetime | None
    consent_source: str | None
    policy_version: str | None
    unsubscribed_at: datetime | None
    delivery_status: str
    soft_bounce_count: int


class ConsentEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_type: str
    source: str
    occurred_at: datetime
    policy_version: str | None
    evidence_reference: str | None
    actor_user_id: uuid.UUID | None
    recorded_at: datetime


class StaffConsentRecord(BaseModel):
    source: Literal["paper_form", "external_form", "verbal", "other"]
    occurred_at: datetime
    policy_version: str = Field(min_length=1, max_length=80)
    evidence_reference: str = Field(min_length=1, max_length=240)

    @field_validator("occurred_at")
    @classmethod
    def require_timezone_and_nonfuture_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must include a timezone")
        if value > datetime.now(value.tzinfo):
            raise ValueError("occurred_at cannot be in the future")
        return value

    @field_validator("policy_version", "evidence_reference")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Value must not be blank")
        return value


class StaffConsentWithdrawal(BaseModel):
    source: Literal["customer_request", "support_record", "other"]
    occurred_at: datetime
    evidence_reference: str = Field(min_length=1, max_length=240)

    @field_validator("occurred_at")
    @classmethod
    def require_timezone_and_nonfuture_time(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must include a timezone")
        if value > datetime.now(value.tzinfo):
            raise ValueError("occurred_at cannot be in the future")
        return value

    @field_validator("evidence_reference")
    @classmethod
    def strip_required_evidence(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("evidence_reference must not be blank")
        return value


class PublicMarketingOptInRequest(BaseModel):
    email: EmailStr
    agree_to_marketing: Literal[True]


class EmailActionTokenRequest(BaseModel):
    token: str = Field(min_length=32, max_length=256)


class PublicConsentActionResponse(BaseModel):
    status: Literal["pending", "subscribed", "unsubscribed"]
    message: str
