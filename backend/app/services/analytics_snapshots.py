import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models.auth import Organization
from app.models.business import AnalyticsSnapshot, Customer, Transaction

SUCCESSFUL_TRANSACTION_STATUSES = ("succeeded", "partially_refunded", "refunded")


def calculate_inactivity_counts(
    db: Session,
    organization_id: uuid.UUID,
    inactivity_days: int,
    as_of: datetime,
    customer_scope=None,
) -> tuple[int, int]:
    cutoff = as_of - timedelta(days=inactivity_days)
    customer_filter = [Customer.id.in_(customer_scope)] if customer_scope is not None else []
    eligible = db.scalar(
        select(func.count(Customer.id)).where(
            Customer.organization_id == organization_id,
            Customer.status == "active",
            func.coalesce(Customer.registered_at, Customer.created_at) <= cutoff,
            *customer_filter,
        )
    ) or 0
    last_purchase = (
        select(
            Transaction.customer_id.label("customer_id"),
            func.max(Transaction.purchase_at).label("last_purchase_at"),
        )
        .where(
            Transaction.organization_id == organization_id,
            Transaction.status.in_(SUCCESSFUL_TRANSACTION_STATUSES),
        )
        .group_by(Transaction.customer_id)
        .subquery()
    )
    churned = db.scalar(
        select(func.count(Customer.id))
        .outerjoin(last_purchase, last_purchase.c.customer_id == Customer.id)
        .where(
            Customer.organization_id == organization_id,
            Customer.status == "active",
            func.coalesce(Customer.registered_at, Customer.created_at) <= cutoff,
            last_purchase.c.last_purchase_at.is_(None)
            | (last_purchase.c.last_purchase_at < cutoff),
            *customer_filter,
        )
    ) or 0
    return int(eligible), int(churned)


def capture_daily_analytics_snapshots(
    db: Session,
    captured_at: datetime | None = None,
) -> int:
    timestamp = captured_at or datetime.now(UTC)
    snapshot_date: date = timestamp.astimezone(UTC).date()
    organizations = db.scalars(select(Organization)).all()
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        insert_snapshot = postgresql_insert
    elif dialect == "sqlite":
        insert_snapshot = sqlite_insert
    else:
        raise RuntimeError(f"Daily analytics snapshots do not support database dialect {dialect!r}")

    for organization in organizations:
        eligible, churned = calculate_inactivity_counts(
            db,
            organization.id,
            organization.churn_inactivity_days,
            timestamp,
        )
        values = {
            "id": uuid.uuid4(),
            "organization_id": organization.id,
            "snapshot_date": snapshot_date,
            "inactivity_days": organization.churn_inactivity_days,
            "eligible_customers": eligible,
            "churned_customers": churned,
            "captured_at": timestamp,
        }
        statement = insert_snapshot(AnalyticsSnapshot).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=[
                AnalyticsSnapshot.organization_id,
                AnalyticsSnapshot.snapshot_date,
                AnalyticsSnapshot.inactivity_days,
            ],
            set_={
                "eligible_customers": eligible,
                "churned_customers": churned,
                "captured_at": timestamp,
            },
        )
        db.execute(statement)

    db.commit()
    return len(organizations)
