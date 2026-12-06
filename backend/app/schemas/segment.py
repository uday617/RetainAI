import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SegmentRule(BaseModel):
    """Small, safe rule language; fields map to fixed database expressions."""

    model_config = ConfigDict(extra="forbid")

    status: str | None = Field(default="active", pattern="^(active|archived)$")
    min_total_spend_cents: int | None = Field(default=None, ge=0)
    min_purchases: int | None = Field(default=None, ge=0)
    inactive_days_at_least: int | None = Field(default=None, ge=1, le=3650)
    inactive_days_at_most: int | None = Field(default=None, ge=0, le=3650)

    @model_validator(mode="after")
    def validate_inactivity_range(self):
        if self.inactive_days_at_least is not None and self.inactive_days_at_most is not None and self.inactive_days_at_least > self.inactive_days_at_most:
            raise ValueError("inactive_days_at_least must not exceed inactive_days_at_most")
        return self


class SegmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    rule: SegmentRule


class SegmentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    rule: SegmentRule | None = None


class SegmentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str | None
    rule: dict
    created_at: datetime
    updated_at: datetime
    member_count: int = 0

