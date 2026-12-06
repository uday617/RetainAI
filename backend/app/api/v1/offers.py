import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole, Organization
from app.models.business import Campaign, Customer, Offer, OfferRedemption, SegmentMembership, Transaction
from app.schemas.offer import OfferCreate, OfferRead

router = APIRouter(prefix="/organizations/{organization_id}/offers", tags=["offers"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
WriterRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST))


def _get_offer(db, organization_id, offer_id, *, lock=False):
    query = select(Offer).where(Offer.organization_id == organization_id, Offer.id == offer_id)
    if lock:
        query = query.with_for_update()
    offer = db.scalar(query)
    if offer is None:
        raise HTTPException(404, "Offer not found")
    return offer


def _evaluate(db, organization_id, offer, customer_id, transaction_id):
    customer = db.scalar(select(Customer).where(Customer.organization_id == organization_id, Customer.id == customer_id))
    transaction = db.scalar(select(Transaction).where(Transaction.organization_id == organization_id, Transaction.id == transaction_id))
    if customer is None or transaction is None:
        raise HTTPException(404, "Customer or transaction not found")
    now = datetime.now(UTC)
    starts_at = offer.starts_at.replace(tzinfo=UTC) if offer.starts_at.tzinfo is None else offer.starts_at
    expires_at = offer.expires_at.replace(tzinfo=UTC) if offer.expires_at.tzinfo is None else offer.expires_at
    reason = None
    net_amount = transaction.amount_cents - transaction.refunded_cents
    min_cents = offer.eligibility_rules.get("min_transaction_cents")
    if transaction.customer_id != customer.id:
        reason = "Transaction does not belong to this customer"
    campaign = db.scalar(select(Campaign).where(Campaign.organization_id == organization_id, Campaign.id == offer.campaign_id))
    if not reason and (campaign is None or campaign.status != "running"):
        reason = "The associated campaign is not active"
    if not reason and campaign.segment_id and not db.scalar(select(SegmentMembership.id).where(SegmentMembership.organization_id == organization_id, SegmentMembership.segment_id == campaign.segment_id, SegmentMembership.customer_id == customer.id, SegmentMembership.exited_at.is_(None))):
        reason = "Customer is not in the campaign audience"
    elif transaction.status not in {"succeeded", "partially_refunded"} or net_amount <= 0:
        reason = "Transaction is not eligible for redemption"
    elif transaction.currency != offer.currency:
        reason = "Transaction currency does not match offer currency"
    elif now < starts_at or now >= expires_at:
        reason = "Offer is outside its valid date range"
    elif min_cents is not None and net_amount < min_cents:
        reason = "Transaction does not meet the minimum spend"
    if not reason and offer.max_redemptions is not None:
        total = db.scalar(select(func.count(OfferRedemption.id)).where(OfferRedemption.organization_id == organization_id, OfferRedemption.offer_id == offer.id)) or 0
        if total >= offer.max_redemptions:
            reason = "Offer redemption limit has been reached"
    customer_redemptions = db.scalar(select(func.count(OfferRedemption.id)).where(OfferRedemption.organization_id == organization_id, OfferRedemption.offer_id == offer.id, OfferRedemption.customer_id == customer.id)) or 0
    if not reason and customer_redemptions >= offer.max_per_customer:
        reason = "Customer redemption limit has been reached"
    if reason:
        return {"eligible": False, "reason": reason, "discount_cents": 0}
    discount = min(net_amount, offer.discount_value if offer.discount_type == "fixed" else net_amount * offer.discount_value // 100)
    return {"eligible": discount > 0, "reason": None if discount > 0 else "Calculated discount is zero", "discount_cents": discount}


@router.get("", response_model=list[OfferRead])
def list_offers(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole, limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    del membership
    return db.scalars(select(Offer).where(Offer.organization_id == organization_id).order_by(Offer.created_at.desc()).limit(limit).offset(offset)).all()


@router.post("", response_model=OfferRead, status_code=status.HTTP_201_CREATED)
def create_offer(organization_id: uuid.UUID, body: OfferCreate, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    campaign = db.scalar(select(Campaign).where(Campaign.organization_id == organization_id, Campaign.id == body.campaign_id))
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    currency = db.get(Organization, organization_id).default_currency
    if body.currency != currency:
        raise HTTPException(422, f"Offer must use this organization's currency ({currency})")
    offer = Offer(organization_id=organization_id, campaign_id=campaign.id, code=body.code.upper(), name=body.name.strip(), description=body.description, discount_type=body.discount_type, discount_value=body.discount_value, currency=body.currency, starts_at=body.starts_at, expires_at=body.expires_at, max_redemptions=body.max_redemptions, max_per_customer=body.max_per_customer, eligibility_rules=body.eligibility_rules.model_dump(exclude_none=True))
    db.add(offer)
    try:
        db.flush()
        db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="offer.created", target_type="offer", target_id=str(offer.id), safe_metadata={"code": offer.code, "discount_type": offer.discount_type}))
        db.commit()
        db.refresh(offer)
        return offer
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An offer with this code already exists") from None


@router.get("/{offer_id}", response_model=OfferRead)
def get_offer(organization_id: uuid.UUID, offer_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    return _get_offer(db, organization_id, offer_id)


@router.post("/{offer_id}/validate")
def validate_offer(organization_id: uuid.UUID, offer_id: uuid.UUID, customer_id: uuid.UUID, transaction_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    offer = _get_offer(db, organization_id, offer_id)
    return _evaluate(db, organization_id, offer, customer_id, transaction_id)


@router.post("/{offer_id}/redeem")
def redeem_offer(organization_id: uuid.UUID, offer_id: uuid.UUID, customer_id: uuid.UUID, transaction_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    offer = _get_offer(db, organization_id, offer_id, lock=True)
    result = _evaluate(db, organization_id, offer, customer_id, transaction_id)
    if not result["eligible"]:
        raise HTTPException(409, result["reason"])
    redemption = OfferRedemption(organization_id=organization_id, offer_id=offer.id, customer_id=customer_id, transaction_id=transaction_id, discount_cents=result["discount_cents"])
    db.add(redemption)
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="offer.redeemed", target_type="offer", target_id=str(offer.id), safe_metadata={"customer_id": str(customer_id), "transaction_id": str(transaction_id), "discount_cents": result["discount_cents"]}))
    db.commit()
    return {"redemption_id": str(redemption.id), "offer_id": str(offer.id), "customer_id": str(customer_id), "transaction_id": str(transaction_id), "discount_cents": result["discount_cents"], "currency": offer.currency}
