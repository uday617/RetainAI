import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.business import (
    Customer,
    CustomerChannelSubscription,
    CustomerConsentEvent,
    CustomerEmailActionToken,
)

CONSENT_POLICY_VERSION = "marketing-email-v1"
OPT_IN_TOKEN_TTL = timedelta(hours=24)
EMAIL_ADAPTER = TypeAdapter(EmailStr)


def get_or_create_subscription(
    db: Session,
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    *,
    lock: bool = False,
) -> CustomerChannelSubscription:
    query = select(CustomerChannelSubscription).where(
        CustomerChannelSubscription.organization_id == organization_id,
        CustomerChannelSubscription.customer_id == customer_id,
        CustomerChannelSubscription.channel == "email",
        CustomerChannelSubscription.purpose == "marketing",
    )
    if lock:
        query = query.with_for_update()
    subscription = db.scalar(query)
    if subscription is None:
        subscription = CustomerChannelSubscription(
            organization_id=organization_id,
            customer_id=customer_id,
        )
        db.add(subscription)
        db.flush()
    return subscription


def hash_action_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_action_token(
    db: Session,
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    action: str,
    *,
    expires_at: datetime | None,
) -> str:
    token = secrets.token_urlsafe(32)
    db.add(CustomerEmailActionToken(
        organization_id=organization_id,
        customer_id=customer_id,
        action=action,
        token_hash=hash_action_token(token),
        expires_at=expires_at,
    ))
    db.flush()
    return token


def record_consent_event(
    db: Session,
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    event_type: str,
    source: str,
    occurred_at: datetime,
    *,
    policy_version: str | None = None,
    evidence_reference: str | None = None,
    actor_user_id: uuid.UUID | None = None,
) -> None:
    db.add(CustomerConsentEvent(
        organization_id=organization_id,
        customer_id=customer_id,
        event_type=event_type,
        source=source,
        occurred_at=occurred_at,
        policy_version=policy_version,
        evidence_reference=evidence_reference,
        actor_user_id=actor_user_id,
        metadata_json={},
    ))


def action_url(path: str, token: str) -> str:
    base_url = get_settings().frontend_url.rstrip("/")
    return f"{base_url}{path}#token={quote(token, safe='')}"


def is_marketing_email_eligible(
    customer: Customer,
    subscription: CustomerChannelSubscription | None,
) -> bool:
    return marketing_email_suppression_reason(customer, subscription) is None


def marketing_email_suppression_reason(
    customer: Customer,
    subscription: CustomerChannelSubscription | None,
) -> str | None:
    if customer.status != "active":
        return "archived_customer"
    if not customer.email:
        return "missing_email"
    try:
        EMAIL_ADAPTER.validate_python(customer.email)
    except ValidationError:
        return "invalid_email"
    if (
        subscription is None
        or subscription.organization_id != customer.organization_id
        or subscription.customer_id != customer.id
        or subscription.channel != "email"
        or subscription.purpose != "marketing"
    ):
        return "consent_unknown"
    if subscription.consent_status == "unknown":
        return "consent_unknown"
    if subscription.consent_status == "pending":
        return "consent_pending"
    if subscription.consent_status == "unsubscribed":
        return "unsubscribed"
    if subscription.consent_status != "subscribed":
        return "consent_unknown"
    if subscription.delivery_status == "invalid":
        return "invalid_email"
    if subscription.delivery_status == "hard_bounced":
        return "hard_bounced"
    if subscription.delivery_status == "soft_bounced":
        return "soft_bounce_suppressed"
    return None


def utc_now() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
