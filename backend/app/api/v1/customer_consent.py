import logging
import smtplib
import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi import Request
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.core.config import get_settings
from app.models.auth import AuditLog, Membership, MembershipRole, Organization
from app.models.business import Customer, CustomerChannelSubscription, CustomerConsentEvent, CustomerEmailActionToken
from app.schemas.customer_consent import (
    ConsentEventRead,
    EmailActionTokenRequest,
    MarketingConsentRead,
    PublicConsentActionResponse,
    PublicMarketingOptInRequest,
    StaffConsentRecord,
    StaffConsentWithdrawal,
)
from app.services.customer_consent import (
    CONSENT_POLICY_VERSION,
    OPT_IN_TOKEN_TTL,
    action_url,
    as_utc,
    get_or_create_subscription,
    hash_action_token,
    issue_action_token,
    record_consent_event,
    utc_now,
)
from app.services.email import EmailNotConfigured, email_is_configured, send_email
from app.services.rate_limit import rate_limiter

logger = logging.getLogger(__name__)
router = APIRouter(tags=["customer consent"])

ReaderRole = Depends(require_organization_role(
    MembershipRole.OWNER,
    MembershipRole.ADMIN,
    MembershipRole.ANALYST,
    MembershipRole.VIEWER,
))
ConsentManagerRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN))
GENERIC_OPT_IN_MESSAGE = "If the address is eligible, a confirmation email will be sent."
INVALID_TOKEN_MESSAGE = "This link is invalid, expired, or no longer available."


def _get_customer(db, organization_id: uuid.UUID, customer_id: uuid.UUID) -> Customer:
    customer = db.scalar(select(Customer).where(
        Customer.organization_id == organization_id,
        Customer.id == customer_id,
    ))
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    return customer


def _consent_read(
    customer: Customer,
    subscription: CustomerChannelSubscription | None,
) -> MarketingConsentRead:
    return MarketingConsentRead(
        customer_id=customer.id,
        consent_status=subscription.consent_status if subscription else "unknown",
        consented_at=subscription.consented_at if subscription else None,
        consent_source=subscription.consent_source if subscription else None,
        policy_version=subscription.policy_version if subscription else None,
        unsubscribed_at=subscription.unsubscribed_at if subscription else None,
        delivery_status=subscription.delivery_status if subscription else "unknown",
        soft_bounce_count=subscription.soft_bounce_count if subscription else 0,
    )


def _revoke_pending_confirmation_tokens(db, organization_id: uuid.UUID, customer_id: uuid.UUID, now) -> None:
    tokens = db.scalars(select(CustomerEmailActionToken).where(
        CustomerEmailActionToken.organization_id == organization_id,
        CustomerEmailActionToken.customer_id == customer_id,
        CustomerEmailActionToken.action == "opt_in_confirmation",
        CustomerEmailActionToken.consumed_at.is_(None),
        CustomerEmailActionToken.revoked_at.is_(None),
    )).all()
    for token in tokens:
        token.revoked_at = now


@router.get(
    "/organizations/{organization_id}/customers/{customer_id}/marketing-consent",
    response_model=MarketingConsentRead,
)
def get_marketing_consent(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
) -> MarketingConsentRead:
    del membership
    customer = _get_customer(db, organization_id, customer_id)
    subscription = db.scalar(select(CustomerChannelSubscription).where(
        CustomerChannelSubscription.organization_id == organization_id,
        CustomerChannelSubscription.customer_id == customer.id,
        CustomerChannelSubscription.channel == "email",
        CustomerChannelSubscription.purpose == "marketing",
    ))
    return _consent_read(customer, subscription)


@router.get(
    "/organizations/{organization_id}/customers/{customer_id}/marketing-consent/events",
    response_model=list[ConsentEventRead],
)
def list_marketing_consent_events(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[ConsentEventRead]:
    del membership
    _get_customer(db, organization_id, customer_id)
    events = db.scalars(
        select(CustomerConsentEvent)
        .where(
            CustomerConsentEvent.organization_id == organization_id,
            CustomerConsentEvent.customer_id == customer_id,
        )
        .order_by(CustomerConsentEvent.recorded_at.desc(), CustomerConsentEvent.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return [ConsentEventRead.model_validate(event) for event in events]


@router.post(
    "/organizations/{organization_id}/customers/{customer_id}/marketing-consent/staff-record",
    response_model=MarketingConsentRead,
)
def record_staff_consent(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    body: StaffConsentRecord,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = ConsentManagerRole,
) -> MarketingConsentRead:
    del membership
    customer = _get_customer(db, organization_id, customer_id)
    if not customer.email:
        raise HTTPException(status_code=409, detail="Customer needs an email address before consent can be recorded")
    subscription = get_or_create_subscription(db, organization_id, customer.id, lock=True)
    if subscription.consent_status == "unsubscribed":
        raise HTTPException(
            status_code=409,
            detail="A previously unsubscribed customer must complete a fresh confirmation",
        )
    if subscription.consent_status == "pending":
        raise HTTPException(status_code=409, detail="A customer confirmation is already pending")

    subscription.consent_status = "subscribed"
    subscription.consented_at = body.occurred_at
    subscription.consent_source = body.source
    subscription.policy_version = body.policy_version
    subscription.unsubscribed_at = None
    record_consent_event(
        db,
        organization_id,
        customer.id,
        "consent_recorded",
        body.source,
        body.occurred_at,
        policy_version=body.policy_version,
        evidence_reference=body.evidence_reference,
        actor_user_id=user.id,
    )
    db.add(AuditLog(
        organization_id=organization_id,
        actor_user_id=user.id,
        action="customer.marketing_consent_recorded",
        target_type="customer",
        target_id=str(customer.id),
        safe_metadata={"source": body.source, "policy_version": body.policy_version},
    ))
    db.commit()
    return _consent_read(customer, subscription)


@router.post(
    "/organizations/{organization_id}/customers/{customer_id}/marketing-consent/staff-withdraw",
    response_model=MarketingConsentRead,
)
def withdraw_staff_consent(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    body: StaffConsentWithdrawal,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = ConsentManagerRole,
) -> MarketingConsentRead:
    del membership
    customer = _get_customer(db, organization_id, customer_id)
    subscription = get_or_create_subscription(db, organization_id, customer.id, lock=True)
    if subscription.consent_status != "unsubscribed":
        subscription.consent_status = "unsubscribed"
        subscription.unsubscribed_at = body.occurred_at
        subscription.consented_at = None
        subscription.consent_source = None
        subscription.policy_version = None
        _revoke_pending_confirmation_tokens(db, organization_id, customer.id, utc_now())
        record_consent_event(
            db,
            organization_id,
            customer.id,
            "consent_withdrawn",
            body.source,
            body.occurred_at,
            evidence_reference=body.evidence_reference,
            actor_user_id=user.id,
        )
        db.add(AuditLog(
            organization_id=organization_id,
            actor_user_id=user.id,
            action="customer.marketing_consent_withdrawn",
            target_type="customer",
            target_id=str(customer.id),
            safe_metadata={"source": body.source},
        ))
        db.commit()
    return _consent_read(customer, subscription)


@router.post(
    "/public/organizations/{organization_id}/marketing-opt-in",
    response_model=PublicConsentActionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def request_marketing_opt_in(
    request: Request,
    organization_id: uuid.UUID,
    body: PublicMarketingOptInRequest,
    db: DbSession,
) -> PublicConsentActionResponse:
    email = str(body.email).strip().lower()
    rate_limiter.enforce(
        request,
        "consent:marketing-opt-in",
        ip_limit=30,
        ip_window_seconds=60,
        identity=f"{organization_id}:{email}",
        identity_limit=3,
        identity_window_seconds=3600,
    )
    if not body.agree_to_marketing:
        raise HTTPException(status_code=422, detail="Explicit marketing consent is required")
    if not email_is_configured():
        raise HTTPException(status_code=503, detail="Email confirmation is not configured")

    customer = db.scalar(select(Customer).where(
        Customer.organization_id == organization_id,
        Customer.email == email,
    ))
    if customer is None:
        return PublicConsentActionResponse(status="pending", message=GENERIC_OPT_IN_MESSAGE)

    subscription = get_or_create_subscription(db, organization_id, customer.id, lock=True)
    if (
        customer.status != "active"
        or subscription.consent_status == "subscribed"
        or subscription.delivery_status in {"invalid", "soft_bounced", "hard_bounced"}
    ):
        return PublicConsentActionResponse(status="pending", message=GENERIC_OPT_IN_MESSAGE)

    now = utc_now()
    _revoke_pending_confirmation_tokens(db, organization_id, customer.id, now)
    subscription.consent_status = "pending"
    subscription.consented_at = None
    subscription.consent_source = None
    subscription.policy_version = CONSENT_POLICY_VERSION
    token = issue_action_token(
        db,
        organization_id,
        customer.id,
        "opt_in_confirmation",
        expires_at=now + OPT_IN_TOKEN_TTL,
    )
    record_consent_event(
        db,
        organization_id,
        customer.id,
        "opt_in_requested",
        "customer_self_service",
        now,
        policy_version=CONSENT_POLICY_VERSION,
    )
    organization = db.get(Organization, organization_id)
    organization_name = organization.name if organization else "this organization"
    db.commit()

    confirmation_url = action_url("/marketing-confirmation", token)
    try:
        send_email(
            email,
            f"Confirm email updates from {organization_name}",
            f"You asked to receive marketing emails from {organization_name}. "
            f"Confirm within 24 hours:\n\n{confirmation_url}\n\n"
            "No marketing email will be sent unless you confirm.",
        )
    except (EmailNotConfigured, OSError, smtplib.SMTPException):
        logger.warning("Customer marketing opt-in confirmation email could not be sent")
        raise HTTPException(status_code=502, detail="Confirmation email could not be sent") from None
    return PublicConsentActionResponse(status="pending", message=GENERIC_OPT_IN_MESSAGE)


@router.post(
    "/public/marketing-opt-in/confirm",
    response_model=PublicConsentActionResponse,
)
def confirm_marketing_opt_in(
    request: Request,
    body: EmailActionTokenRequest,
    db: DbSession,
) -> PublicConsentActionResponse:
    rate_limiter.enforce(
        request,
        "consent:marketing-opt-in-confirm",
        ip_limit=30,
        ip_window_seconds=60,
    )
    token = db.scalar(select(CustomerEmailActionToken).where(
        CustomerEmailActionToken.token_hash == hash_action_token(body.token),
    ).with_for_update())
    now = utc_now()
    if (
        token is None
        or token.action != "opt_in_confirmation"
        or token.consumed_at is not None
        or token.revoked_at is not None
        or token.expires_at is None
        or as_utc(token.expires_at) <= now
    ):
        raise HTTPException(status_code=400, detail=INVALID_TOKEN_MESSAGE)

    customer = db.scalar(select(Customer).where(
        Customer.organization_id == token.organization_id,
        Customer.id == token.customer_id,
    ))
    if customer is None or customer.status != "active" or not customer.email:
        raise HTTPException(status_code=400, detail=INVALID_TOKEN_MESSAGE)
    subscription = get_or_create_subscription(
        db,
        token.organization_id,
        customer.id,
        lock=True,
    )
    if subscription.consent_status == "unsubscribed":
        raise HTTPException(status_code=400, detail=INVALID_TOKEN_MESSAGE)

    policy_version = subscription.policy_version or CONSENT_POLICY_VERSION
    subscription.consent_status = "subscribed"
    subscription.consented_at = now
    subscription.consent_source = "customer_self_service"
    subscription.policy_version = policy_version
    subscription.unsubscribed_at = None
    token.consumed_at = now
    unsubscribe_token = issue_action_token(
        db,
        token.organization_id,
        customer.id,
        "unsubscribe",
        expires_at=None,
    )
    record_consent_event(
        db,
        token.organization_id,
        customer.id,
        "opt_in_confirmed",
        "customer_self_service",
        now,
        policy_version=policy_version,
    )
    db.commit()

    unsubscribe_url = action_url("/unsubscribe", unsubscribe_token)
    try:
        send_email(
            customer.email,
            "Email subscription confirmed",
            f"You are subscribed to marketing email from your organization. "
            f"You can unsubscribe at any time:\n\n{unsubscribe_url}",
        )
    except (EmailNotConfigured, OSError, smtplib.SMTPException):
        logger.warning("Customer marketing confirmation receipt could not be sent")
    return PublicConsentActionResponse(status="subscribed", message="Your subscription is confirmed.")


@router.post(
    "/public/unsubscribe",
    response_model=PublicConsentActionResponse,
)
def unsubscribe_from_marketing(
    request: Request,
    body: EmailActionTokenRequest,
    db: DbSession,
) -> PublicConsentActionResponse:
    rate_limiter.enforce(
        request,
        "consent:unsubscribe",
        ip_limit=60,
        ip_window_seconds=60,
    )
    token = db.scalar(select(CustomerEmailActionToken).where(
        CustomerEmailActionToken.token_hash == hash_action_token(body.token),
    ).with_for_update())
    if (
        token is None
        or token.action != "unsubscribe"
        or token.revoked_at is not None
        or (token.expires_at is not None and as_utc(token.expires_at) <= utc_now())
    ):
        raise HTTPException(status_code=400, detail=INVALID_TOKEN_MESSAGE)

    customer = db.scalar(select(Customer).where(
        Customer.organization_id == token.organization_id,
        Customer.id == token.customer_id,
    ))
    if customer is None:
        raise HTTPException(status_code=400, detail=INVALID_TOKEN_MESSAGE)
    subscription = get_or_create_subscription(
        db,
        token.organization_id,
        customer.id,
        lock=True,
    )
    if subscription.consent_status != "unsubscribed":
        now = utc_now()
        subscription.consent_status = "unsubscribed"
        subscription.unsubscribed_at = now
        subscription.consented_at = None
        subscription.consent_source = None
        subscription.policy_version = None
        _revoke_pending_confirmation_tokens(db, token.organization_id, customer.id, now)
        record_consent_event(
            db,
            token.organization_id,
            customer.id,
            "consent_withdrawn",
            "customer_self_service",
            now,
        )
        db.commit()
    return PublicConsentActionResponse(
        status="unsubscribed",
        message="You are unsubscribed from marketing email.",
    )
