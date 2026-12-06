import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.business import (
    CampaignBounceEvent,
    CampaignDeliveryAttempt,
    CampaignRecipient,
    Customer,
    CustomerChannelSubscription,
)
from app.services.customer_consent import as_utc, get_or_create_subscription, record_consent_event, utc_now


@dataclass(frozen=True)
class CampaignBounceResult:
    duplicate: bool
    applied: bool
    delivery_status: str | None


def recipient_email_fingerprint(email: str) -> str:
    key = get_settings().jwt_secret_key.get_secret_value().encode("utf-8")
    normalized_email = email.strip().casefold().encode("utf-8")
    return hmac.new(key, normalized_email, hashlib.sha256).hexdigest()


def record_campaign_bounce(
    db: Session,
    organization_id: uuid.UUID,
    campaign_recipient_id: uuid.UUID,
    attempt_number: int,
    provider_name: str,
    provider_event_id: str,
    event_type: str,
    occurred_at: datetime,
) -> CampaignBounceResult | None:
    provider = provider_name.strip().lower()
    event_id = provider_event_id.strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,39}", provider):
        raise ValueError("Invalid bounce provider identifier")
    if not event_id or len(event_id) > 180:
        raise ValueError("Invalid bounce event identifier")
    if event_type not in {"soft_bounce", "hard_bounce", "invalid_email"}:
        raise ValueError("Unsupported bounce event type")

    occurred_at = as_utc(occurred_at)
    now = utc_now()
    if occurred_at > now + timedelta(minutes=5):
        raise ValueError("Bounce event timestamp is in the future")

    duplicate = db.scalar(select(CampaignBounceEvent).where(
        CampaignBounceEvent.organization_id == organization_id,
        CampaignBounceEvent.provider_name == provider,
        CampaignBounceEvent.provider_event_id == event_id,
    ))
    if duplicate is not None:
        return CampaignBounceResult(
            duplicate=True,
            applied=duplicate.disposition == "applied",
            delivery_status=None,
        )

    recipient = db.scalar(select(CampaignRecipient).where(
        CampaignRecipient.organization_id == organization_id,
        CampaignRecipient.id == campaign_recipient_id,
    ).with_for_update())
    if recipient is None:
        return None

    attempt = db.scalar(select(CampaignDeliveryAttempt).where(
        CampaignDeliveryAttempt.organization_id == organization_id,
        CampaignDeliveryAttempt.campaign_recipient_id == campaign_recipient_id,
        CampaignDeliveryAttempt.attempt_number == attempt_number,
    ))
    customer = db.scalar(select(Customer).where(
        Customer.organization_id == organization_id,
        Customer.id == recipient.customer_id,
    ).with_for_update())
    if customer is None:
        return None

    current_email_matches = (
        attempt is not None
        and attempt.outcome == "accepted"
        and attempt.recipient_email_fingerprint is not None
        and customer.email is not None
        and hmac.compare_digest(
            attempt.recipient_email_fingerprint,
            recipient_email_fingerprint(customer.email),
        )
    )
    subscription = None
    if current_email_matches:
        subscription = get_or_create_subscription(
            db, organization_id, customer.id, lock=True,
        )
    event = CampaignBounceEvent(
        organization_id=organization_id,
        campaign_recipient_id=campaign_recipient_id,
        attempt_number=attempt_number,
        provider_name=provider,
        provider_event_id=event_id,
        event_type=event_type,
        disposition="applied" if current_email_matches else "stale_attempt",
        occurred_at=occurred_at,
    )
    try:
        with db.begin_nested():
            db.add(event)
            db.flush()
    except IntegrityError:
        existing = db.scalar(select(CampaignBounceEvent).where(
            CampaignBounceEvent.organization_id == organization_id,
            CampaignBounceEvent.provider_name == provider,
            CampaignBounceEvent.provider_event_id == event_id,
        ))
        if existing is None:
            raise
        return CampaignBounceResult(
            duplicate=True,
            applied=existing.disposition == "applied",
            delivery_status=None,
        )

    if not current_email_matches or subscription is None:
        return CampaignBounceResult(duplicate=False, applied=False, delivery_status=None)

    mapped_event = {
        "soft_bounce": "soft_bounce",
        "hard_bounce": "hard_bounce",
        "invalid_email": "invalid_email",
    }[event_type]
    record_consent_event(
        db,
        organization_id,
        customer.id,
        mapped_event,
        provider,
        occurred_at,
    )
    last_bounced_at = as_utc(subscription.last_bounced_at) if subscription.last_bounced_at else None
    subscription.last_bounced_at = max(last_bounced_at, occurred_at) if last_bounced_at else occurred_at

    if event_type == "invalid_email":
        subscription.delivery_status = "invalid"
    elif event_type == "hard_bounce" and subscription.delivery_status != "invalid":
        subscription.delivery_status = "hard_bounced"
    elif event_type == "soft_bounce":
        subscription.soft_bounce_count += 1
        if (
            subscription.soft_bounce_count >= get_settings().customer_soft_bounce_threshold
            and subscription.delivery_status not in {"invalid", "hard_bounced"}
        ):
            subscription.delivery_status = "soft_bounced"

    if recipient.status in {"accepted", "sent", "delivered"}:
        recipient.status = "bounced"
        recipient.last_error = event_type

    return CampaignBounceResult(
        duplicate=False,
        applied=True,
        delivery_status=subscription.delivery_status,
    )
