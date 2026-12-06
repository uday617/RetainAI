from datetime import UTC, datetime, timedelta
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.business import ActivityEvent, Customer, Transaction

FEATURE_NAMES = ["recency_days", "purchase_count_365d", "spend_cents_365d", "avg_order_cents_365d", "event_count_90d", "support_events_90d"]
SUCCESSFUL = ("succeeded", "partially_refunded", "refunded")


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def customer_feature_rows(db: Session, organization_id: uuid.UUID, customers: list[Customer], now: datetime | None = None) -> list[dict[str, float]]:
    now = now or datetime.now(UTC)
    customer_ids = [customer.id for customer in customers]
    if not customer_ids:
        return []
    start_365 = now - timedelta(days=365)
    start_90 = now - timedelta(days=90)
    transactions = db.scalars(select(Transaction).where(Transaction.organization_id == organization_id, Transaction.customer_id.in_(customer_ids), Transaction.status.in_(SUCCESSFUL))).all()
    events = db.scalars(select(ActivityEvent).where(ActivityEvent.organization_id == organization_id, ActivityEvent.customer_id.in_(customer_ids), ActivityEvent.occurred_at >= start_90)).all()
    tx_by_customer: dict[uuid.UUID, list[Transaction]] = {customer_id: [] for customer_id in customer_ids}
    for transaction in transactions:
        tx_by_customer[transaction.customer_id].append(transaction)
    event_counts: dict[uuid.UUID, list] = {customer_id: [0, 0] for customer_id in customer_ids}
    for event in events:
        event_counts[event.customer_id][0] += 1
        if event.event_type == "support_request":
            event_counts[event.customer_id][1] += 1
    rows = []
    for customer in customers:
        successful = tx_by_customer[customer.id]
        recent = [item for item in successful if _utc(item.purchase_at) >= start_365]
        last_purchase = max((_utc(item.purchase_at) for item in successful), default=None)
        anchor = last_purchase or _utc(customer.registered_at or customer.created_at)
        spend = sum(item.amount_cents - item.refunded_cents for item in recent)
        count = len(recent)
        event_count, support_count = event_counts[customer.id]
        rows.append({
            "recency_days": float(max(0, (now - anchor).days)),
            "purchase_count_365d": float(count),
            "spend_cents_365d": float(spend),
            "avg_order_cents_365d": float(spend / count) if count else 0.0,
            "event_count_90d": float(event_count),
            "support_events_90d": float(support_count),
        })
    return rows
