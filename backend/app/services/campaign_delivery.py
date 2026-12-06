import hashlib
import html
import logging
import secrets
import smtplib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.auth import Organization
from app.models.business import (
    Campaign,
    CampaignDeliveryAttempt,
    CampaignExperiment,
    CampaignExperimentAssignment,
    CampaignRecipient,
    Customer,
    CustomerChannelSubscription,
    CustomerEmailActionToken,
)
from app.services.customer_consent import (
    action_url,
    hash_action_token,
    issue_action_token,
    marketing_email_suppression_reason,
    utc_now,
)
from app.services.campaign_bounces import recipient_email_fingerprint
from app.services.email import EmailNotConfigured, send_email

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CampaignRecipientClaim:
    recipient_id: uuid.UUID
    claim_token: str
    email: str


class CampaignDeliveryDisabled(Exception):
    pass


def _experiment_delivery_suppression_reason(
    db: Session,
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> str | None:
    has_experiment = db.scalar(select(CampaignExperiment.id).where(
        CampaignExperiment.organization_id == organization_id,
        CampaignExperiment.campaign_id == campaign_id,
    ))
    if has_experiment is None:
        return None
    variant = db.scalar(select(CampaignExperimentAssignment.variant).where(
        CampaignExperimentAssignment.organization_id == organization_id,
        CampaignExperimentAssignment.campaign_id == campaign_id,
        CampaignExperimentAssignment.customer_id == customer_id,
    ))
    if variant == "control":
        return "experiment_control"
    if variant != "treatment":
        return "experiment_unassigned"
    return None


def mailpit_campaign_delivery_enabled() -> bool:
    settings = get_settings()
    return (
        settings.app_env.lower() != "production"
        and settings.campaign_email_mode == "mailpit"
        and (settings.smtp_host or "").lower() in {"mailpit", "localhost", "127.0.0.1", "::1"}
        and settings.smtp_port == 1025
        and not settings.smtp_starttls
        and bool(settings.smtp_from_email)
    )


def render_campaign_email(
    organization_name: str,
    campaign_name: str,
    objective: str,
    unsubscribe_url: str,
) -> tuple[str, str, str]:
    subject = f"{campaign_name}: an update from {organization_name}"
    text_body = (
        f"{organization_name}\n\n{campaign_name}\n\n{objective}\n\n"
        "You are receiving this message because you subscribed to marketing email "
        f"from {organization_name}.\n\n"
        f"Unsubscribe: {unsubscribe_url}\n"
    )
    html_body = (
        "<!doctype html><html><body>"
        f"<h1>{html.escape(campaign_name)}</h1>"
        f"<p>{html.escape(objective)}</p>"
        f"<p>You are receiving this message because you subscribed to marketing email "
        f"from {html.escape(organization_name)}.</p>"
        f'<p><a href="{html.escape(unsubscribe_url, quote=True)}">Unsubscribe</a></p>'
        "</body></html>"
    )
    return subject, text_body, html_body


def claim_next_campaign_recipient(
    db: Session,
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    *,
    lease_duration: timedelta = timedelta(minutes=5),
) -> CampaignRecipientClaim | None:
    campaign = db.scalar(select(Campaign).where(
        Campaign.organization_id == organization_id,
        Campaign.id == campaign_id,
        Campaign.channel == "email",
        Campaign.status == "running",
    ))
    if campaign is None:
        return None

    now = datetime.now(UTC)
    expired_claims = db.scalars(
        select(CampaignRecipient)
        .where(
            CampaignRecipient.organization_id == organization_id,
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.status == "sending",
            CampaignRecipient.claim_expires_at <= now,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for expired in expired_claims:
        attempt = db.scalar(select(CampaignDeliveryAttempt).where(
            CampaignDeliveryAttempt.organization_id == organization_id,
            CampaignDeliveryAttempt.campaign_recipient_id == expired.id,
            CampaignDeliveryAttempt.attempt_number == expired.attempt_count,
        ))
        if attempt is not None and attempt.outcome == "sending":
            attempt.outcome = "outcome_unknown"
            attempt.error_code = "claim_expired"
            attempt.finished_at = now
        expired.status = "failed"
        expired.last_error = "claim_expired_outcome_unknown"
        expired.claim_token = None
        expired.claimed_at = None
        expired.claim_expires_at = None
    if expired_claims:
        db.commit()

    while True:
        now = datetime.now(UTC)
        recipient = db.scalar(
            select(CampaignRecipient)
            .where(
                CampaignRecipient.organization_id == organization_id,
                CampaignRecipient.campaign_id == campaign_id,
                CampaignRecipient.status == "queued",
                or_(
                    CampaignRecipient.next_attempt_at.is_(None),
                    CampaignRecipient.next_attempt_at <= now,
                ),
            )
            .order_by(CampaignRecipient.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if recipient is None:
            return None

        experiment_suppression = _experiment_delivery_suppression_reason(
            db,
            organization_id,
            campaign_id,
            recipient.customer_id,
        )
        if experiment_suppression:
            recipient.status = "suppressed"
            recipient.suppression_reason = experiment_suppression
            recipient.claim_token = None
            recipient.claimed_at = None
            recipient.claim_expires_at = None
            db.commit()
            continue

        customer = db.scalar(select(Customer).where(
            Customer.organization_id == organization_id,
            Customer.id == recipient.customer_id,
        ).with_for_update())
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == organization_id,
            CustomerChannelSubscription.customer_id == recipient.customer_id,
            CustomerChannelSubscription.channel == "email",
            CustomerChannelSubscription.purpose == "marketing",
        ).with_for_update())
        suppression_reason = (
            marketing_email_suppression_reason(customer, subscription)
            if customer is not None
            else "customer_missing"
        )
        if suppression_reason:
            recipient.status = "suppressed"
            recipient.suppression_reason = suppression_reason
            recipient.claim_token = None
            recipient.claimed_at = None
            recipient.claim_expires_at = None
            db.commit()
            continue

        claim_token = secrets.token_urlsafe(32)
        recipient.status = "sending"
        recipient.attempt_count += 1
        recipient.claim_token = claim_token
        recipient.claimed_at = now
        recipient.claim_expires_at = now + lease_duration
        db.commit()
        return CampaignRecipientClaim(
            recipient_id=recipient.id,
            claim_token=claim_token,
            email=customer.email,
        )


def verify_campaign_recipient_before_send(
    db: Session,
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    recipient_id: uuid.UUID,
    claim_token: str,
) -> CampaignRecipientClaim | None:
    now = datetime.now(UTC)
    recipient = db.scalar(select(CampaignRecipient).where(
        CampaignRecipient.organization_id == organization_id,
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.id == recipient_id,
        CampaignRecipient.status == "sending",
        CampaignRecipient.claim_token == claim_token,
        CampaignRecipient.claim_expires_at > now,
    ).with_for_update())
    if recipient is None:
        return None

    campaign = db.scalar(select(Campaign).where(
        Campaign.organization_id == organization_id,
        Campaign.id == campaign_id,
        Campaign.channel == "email",
        Campaign.status == "running",
    ))
    customer = db.scalar(select(Customer).where(
        Customer.organization_id == organization_id,
        Customer.id == recipient.customer_id,
    ))
    subscription = db.scalar(select(CustomerChannelSubscription).where(
        CustomerChannelSubscription.organization_id == organization_id,
        CustomerChannelSubscription.customer_id == recipient.customer_id,
        CustomerChannelSubscription.channel == "email",
        CustomerChannelSubscription.purpose == "marketing",
    ))
    suppression_reason = "campaign_inactive" if campaign is None else None
    if suppression_reason is None and customer is None:
        suppression_reason = "customer_missing"
    if suppression_reason is None:
        suppression_reason = _experiment_delivery_suppression_reason(
            db,
            organization_id,
            campaign_id,
            recipient.customer_id,
        )
    if suppression_reason is None and customer is not None:
        suppression_reason = marketing_email_suppression_reason(customer, subscription)
    if suppression_reason:
        recipient.status = "suppressed"
        recipient.suppression_reason = suppression_reason
        recipient.claim_token = None
        recipient.claimed_at = None
        recipient.claim_expires_at = None
        db.commit()
        return None

    db.commit()
    return CampaignRecipientClaim(
        recipient_id=recipient.id,
        claim_token=claim_token,
        email=customer.email,
    )


def _smtp_response_code(exc: smtplib.SMTPException) -> int | None:
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [response[0] for response in exc.recipients.values()]
        return codes[0] if codes and all(code == codes[0] for code in codes) else None
    if isinstance(exc, smtplib.SMTPResponseException):
        return exc.smtp_code
    return None


def _revoke_action_token(db: Session, token: str, now: datetime) -> None:
    action_token = db.scalar(select(CustomerEmailActionToken).where(
        CustomerEmailActionToken.token_hash == hash_action_token(token),
    ))
    if action_token is not None and action_token.revoked_at is None:
        action_token.revoked_at = now


def _finish_attempt(
    db: Session,
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    claim: CampaignRecipientClaim,
    unsubscribe_token: str,
    outcome: str,
    error_code: str | None,
    *,
    retry_delay: timedelta | None = None,
) -> str:
    now = utc_now()
    recipient = db.scalar(select(CampaignRecipient).where(
        CampaignRecipient.organization_id == organization_id,
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.id == claim.recipient_id,
        CampaignRecipient.status == "sending",
        CampaignRecipient.claim_token == claim.claim_token,
    ).with_for_update())
    if recipient is None:
        db.rollback()
        return "stale"

    attempt = db.scalar(select(CampaignDeliveryAttempt).where(
        CampaignDeliveryAttempt.organization_id == organization_id,
        CampaignDeliveryAttempt.campaign_recipient_id == recipient.id,
        CampaignDeliveryAttempt.attempt_number == recipient.attempt_count,
    ))
    if attempt is None:
        db.rollback()
        raise RuntimeError("Campaign delivery attempt record is missing")

    attempt.outcome = outcome
    attempt.error_code = error_code
    attempt.finished_at = now
    if outcome == "accepted":
        attempt.smtp_accepted_at = now
        recipient.status = "accepted"
        recipient.accepted_at = now
        recipient.sent_at = now
        recipient.last_error = None
        recipient.next_attempt_at = None
    elif outcome == "retryable_failure" and retry_delay is not None:
        if recipient.attempt_count < get_settings().campaign_email_max_attempts:
            recipient.status = "queued"
            recipient.next_attempt_at = now + retry_delay
        else:
            recipient.status = "failed"
            recipient.next_attempt_at = None
            attempt.outcome = "terminal_failure"
            attempt.error_code = "retry_limit_reached"
            outcome = "terminal_failure"
        recipient.last_error = error_code
        _revoke_action_token(db, unsubscribe_token, now)
    else:
        recipient.status = "failed"
        recipient.last_error = error_code
        recipient.next_attempt_at = None
        _revoke_action_token(db, unsubscribe_token, now)

    recipient.claim_token = None
    recipient.claimed_at = None
    recipient.claim_expires_at = None
    db.commit()
    return outcome


def deliver_campaign_batch(
    db: Session,
    organization_id: uuid.UUID,
    campaign_id: uuid.UUID,
    *,
    max_recipients: int = 5,
) -> dict[str, int | bool]:
    if not mailpit_campaign_delivery_enabled():
        raise CampaignDeliveryDisabled
    if not 1 <= max_recipients <= 10:
        raise ValueError("max_recipients must be between 1 and 10")

    campaign = db.scalar(select(Campaign).where(
        Campaign.organization_id == organization_id,
        Campaign.id == campaign_id,
        Campaign.channel == "email",
        Campaign.status == "running",
    ))
    if campaign is None:
        raise ValueError("Campaign is not an active email campaign")
    organization_name = db.scalar(select(Organization.name).where(
        Organization.id == organization_id,
    ))
    if organization_name is None:
        raise ValueError("Campaign organization was not found")

    suppressed_before = db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.organization_id == organization_id,
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.status == "suppressed",
    )) or 0
    accepted = failed = retry_scheduled = attempted = 0
    for _ in range(max_recipients):
        claim = claim_next_campaign_recipient(db, organization_id, campaign_id)
        if claim is None:
            break
        recipient = db.scalar(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_id,
            CampaignRecipient.id == claim.recipient_id,
            CampaignRecipient.claim_token == claim.claim_token,
        ))
        if recipient is None:
            continue

        unsubscribe_token = issue_action_token(
            db,
            organization_id,
            recipient.customer_id,
            "unsubscribe",
            expires_at=None,
        )
        attempt = CampaignDeliveryAttempt(
            organization_id=organization_id,
            campaign_recipient_id=recipient.id,
            attempt_number=recipient.attempt_count,
            outcome="sending",
        )
        db.add(attempt)
        db.commit()

        verified_claim = verify_campaign_recipient_before_send(
            db,
            organization_id,
            campaign_id,
            claim.recipient_id,
            claim.claim_token,
        )
        if verified_claim is None:
            attempt = db.scalar(select(CampaignDeliveryAttempt).where(
                CampaignDeliveryAttempt.organization_id == organization_id,
                CampaignDeliveryAttempt.campaign_recipient_id == claim.recipient_id,
                CampaignDeliveryAttempt.attempt_number == recipient.attempt_count,
            ))
            if attempt is not None:
                attempt.outcome = "suppressed"
                attempt.error_code = "eligibility_changed"
                attempt.finished_at = utc_now()
            _revoke_action_token(db, unsubscribe_token, utc_now())
            db.commit()
            continue

        attempt = db.scalar(select(CampaignDeliveryAttempt).where(
            CampaignDeliveryAttempt.organization_id == organization_id,
            CampaignDeliveryAttempt.campaign_recipient_id == claim.recipient_id,
            CampaignDeliveryAttempt.attempt_number == recipient.attempt_count,
        ))
        if attempt is None:
            raise RuntimeError("Campaign delivery attempt record is missing")
        attempt.recipient_email_fingerprint = recipient_email_fingerprint(verified_claim.email)
        db.commit()

        unsubscribe_url = action_url("/unsubscribe", unsubscribe_token)
        subject, body, html_body = render_campaign_email(
            organization_name,
            campaign.name,
            campaign.objective,
            unsubscribe_url,
        )
        message_id = hashlib.sha256(
            (recipient.idempotency_key or str(recipient.id)).encode("utf-8")
        ).hexdigest()
        attempted += 1
        try:
            send_email(
                verified_claim.email,
                subject,
                body,
                html_body=html_body,
                headers={
                    "List-Unsubscribe": f"<{unsubscribe_url}>",
                    "Message-ID": f"<{message_id}@retainai.local>",
                },
            )
        except EmailNotConfigured:
            result = _finish_attempt(
                db,
                organization_id,
                campaign_id,
                claim,
                unsubscribe_token,
                "terminal_failure",
                "smtp_not_configured",
            )
            failed += result == "terminal_failure"
            logger.warning(
                "Campaign email failed campaign_id=%s recipient_id=%s outcome=%s",
                campaign_id,
                claim.recipient_id,
                result,
            )
        except (OSError, smtplib.SMTPException) as exc:
            code = _smtp_response_code(exc)
            if code is not None and 400 <= code < 500:
                delay_seconds = min(60 * (2 ** max(0, recipient.attempt_count - 1)), 3600)
                result = _finish_attempt(
                    db,
                    organization_id,
                    campaign_id,
                    claim,
                    unsubscribe_token,
                    "retryable_failure",
                    "smtp_temporary_rejection",
                    retry_delay=timedelta(seconds=delay_seconds),
                )
                retry_scheduled += result == "retryable_failure"
                failed += result == "terminal_failure"
            else:
                result = _finish_attempt(
                    db,
                    organization_id,
                    campaign_id,
                    claim,
                    unsubscribe_token,
                    "outcome_unknown",
                    "smtp_outcome_unknown",
                )
                failed += result == "outcome_unknown"
            logger.warning(
                "Campaign email failed campaign_id=%s recipient_id=%s outcome=%s",
                campaign_id,
                claim.recipient_id,
                result,
            )
        else:
            result = _finish_attempt(
                db,
                organization_id,
                campaign_id,
                claim,
                unsubscribe_token,
                "accepted",
                None,
            )
            accepted += result == "accepted"
            failed += result == "stale"

    suppressed_after = db.scalar(select(func.count(CampaignRecipient.id)).where(
        CampaignRecipient.organization_id == organization_id,
        CampaignRecipient.campaign_id == campaign_id,
        CampaignRecipient.status == "suppressed",
    )) or 0
    return {
        "attempted": attempted,
        "accepted_by_smtp": accepted,
        "suppressed": max(0, suppressed_after - suppressed_before),
        "failed": failed,
        "retry_scheduled": retry_scheduled,
        "delivery_confirmed": False,
    }
