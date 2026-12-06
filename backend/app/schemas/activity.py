import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


EventType = Literal[
    "login", "product_view", "add_to_cart", "purchase", "subscription_renewal",
    "support_request", "refund", "cancellation", "email_interaction",
]


class ActivityCreate(BaseModel):
    event_type: EventType
    occurred_at: datetime
    metadata: dict[str, Any] = Field(default_factory=dict)


class ActivityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    customer_id: uuid.UUID
    event_type: str
    occurred_at: datetime
    metadata: dict[str, Any]


class ActivityPage(BaseModel):
    items: list[ActivityRead]
    total: int
    limit: int
    offset: int
