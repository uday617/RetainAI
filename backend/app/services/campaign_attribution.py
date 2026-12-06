import uuid

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.business import Offer, OfferRedemption, Transaction

SUCCESSFUL_TRANSACTION_STATUSES = {"succeeded", "partially_refunded", "refunded"}


def calculate_offer_attribution(rows) -> dict[str, int | str]:
    attributed_revenue_cents = 0
    attributed_transaction_count = 0
    ambiguous_transactions_excluded = 0
    for status, amount_cents, refunded_cents, campaign_count in rows:
        net_amount_cents = max(amount_cents - refunded_cents, 0)
        if status not in SUCCESSFUL_TRANSACTION_STATUSES or net_amount_cents == 0:
            continue
        if campaign_count > 1:
            ambiguous_transactions_excluded += 1
            continue
        attributed_revenue_cents += net_amount_cents
        attributed_transaction_count += 1

    return {
        "offer_attributed_revenue_cents": attributed_revenue_cents,
        "offer_attributed_transaction_count": attributed_transaction_count,
        "ambiguous_transactions_excluded": ambiguous_transactions_excluded,
        "attribution_method": "explicit_offer_redemption",
        "attribution_note": (
            "Counts each distinct successful transaction once when an offer explicitly linked to this "
            "campaign was redeemed. Revenue is transaction amount less recorded refunds. Transactions "
            "linked to offers from multiple campaigns are excluded. Unlinked purchases are not attributed. "
            "This descriptive attribution does not establish campaign-caused revenue; randomized lift, "
            "when available, is reported separately."
        ),
        "incremental_revenue_cents": None,
        "incremental_revenue_note": (
            "Offer-attributed revenue is descriptive and does not establish campaign-caused revenue. "
            "See the separate campaign experiment report for randomized lift when valid outcome data exists."
        ),
    }


def campaign_offer_attribution(db: Session, organization_id: uuid.UUID, campaign_id: uuid.UUID):
    campaign_transactions = (
        select(
            Offer.campaign_id.label("campaign_id"),
            OfferRedemption.transaction_id.label("transaction_id"),
        )
        .select_from(OfferRedemption)
        .join(
            Offer,
            and_(
                Offer.organization_id == OfferRedemption.organization_id,
                Offer.id == OfferRedemption.offer_id,
            ),
        )
        .join(
            Transaction,
            and_(
                Transaction.organization_id == OfferRedemption.organization_id,
                Transaction.id == OfferRedemption.transaction_id,
                Transaction.customer_id == OfferRedemption.customer_id,
            ),
        )
        .where(OfferRedemption.organization_id == organization_id)
        .distinct()
        .subquery()
    )
    campaign_counts = (
        select(
            campaign_transactions.c.transaction_id,
            func.count().label("campaign_count"),
        )
        .group_by(campaign_transactions.c.transaction_id)
        .subquery()
    )
    rows = db.execute(
        select(
            Transaction.status,
            Transaction.amount_cents,
            Transaction.refunded_cents,
        )
        .add_columns(campaign_counts.c.campaign_count)
        .select_from(campaign_transactions)
        .join(
            Transaction,
            and_(
                Transaction.organization_id == organization_id,
                Transaction.id == campaign_transactions.c.transaction_id,
            ),
        )
        .join(
            campaign_counts,
            campaign_counts.c.transaction_id == campaign_transactions.c.transaction_id,
        )
        .where(
            campaign_transactions.c.campaign_id == campaign_id,
            Transaction.status.in_(SUCCESSFUL_TRANSACTION_STATUSES),
            Transaction.amount_cents > Transaction.refunded_cents,
        )
    ).all()
    return calculate_offer_attribution(rows)
