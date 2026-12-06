import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, func, select

from app.api.deps import DbSession, require_organization_role
from app.models.auth import Membership, MembershipRole, Organization
from app.models.business import AnalyticsSnapshot, Customer, Prediction, Segment, SegmentMembership, Transaction
from app.services.analytics_snapshots import calculate_inactivity_counts

router = APIRouter(prefix="/organizations/{organization_id}/analytics", tags=["analytics"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
SUCCESSFUL = ("succeeded", "partially_refunded", "refunded")


def _segment_customer_scope(db, organization_id: uuid.UUID, segment_id: uuid.UUID | None):
    if segment_id is None:
        return None
    if db.scalar(select(Segment.id).where(Segment.organization_id == organization_id, Segment.id == segment_id)) is None:
        raise HTTPException(status_code=404, detail="Segment not found")
    return select(SegmentMembership.customer_id).where(
        SegmentMembership.organization_id == organization_id,
        SegmentMembership.segment_id == segment_id,
        SegmentMembership.exited_at.is_(None),
    )


@router.get("/summary")
def dashboard_summary(
    organization_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    inactivity_days: int | None = Query(default=None, ge=30, le=365),
    segment_id: uuid.UUID | None = None,
) -> dict:
    del membership
    customer_scope = _segment_customer_scope(db, organization_id, segment_id)
    customer_filter = [Customer.id.in_(customer_scope)] if customer_scope is not None else []
    transaction_filter = [Transaction.customer_id.in_(customer_scope)] if customer_scope is not None else []
    now = datetime.now(UTC)
    organization = db.get(Organization, organization_id)
    inactivity_window = inactivity_days or organization.churn_inactivity_days
    total = db.scalar(select(func.count(Customer.id)).where(Customer.organization_id == organization_id, *customer_filter)) or 0
    active = db.scalar(select(func.count(Customer.id)).where(Customer.organization_id == organization_id, Customer.status == "active", *customer_filter)) or 0
    eligible, churned = calculate_inactivity_counts(
        db,
        organization_id,
        inactivity_window,
        now,
        customer_scope,
    )
    latest = (
        select(
            Prediction.customer_id.label("customer_id"),
            Prediction.probability.label("probability"),
            Prediction.risk_band.label("risk_band"),
            func.row_number().over(
                partition_by=Prediction.customer_id,
                order_by=(Prediction.predicted_at.desc(), Prediction.id.desc()),
            ).label("rank"),
        )
        .where(Prediction.organization_id == organization_id)
        .subquery()
    )
    latest_active = select(latest.c.customer_id, latest.c.probability, latest.c.risk_band).select_from(
        latest.join(
            Customer,
            and_(Customer.id == latest.c.customer_id, Customer.organization_id == organization_id, Customer.status == "active"),
        )
    ).where(latest.c.rank == 1, *customer_filter).subquery()
    at_risk = db.scalar(select(func.count()).select_from(latest_active).where(latest_active.c.risk_band.in_(["medium", "high"]))) or 0
    high_risk = db.scalar(select(func.count()).select_from(latest_active).where(latest_active.c.risk_band == "high")) or 0
    risk_distribution = {band: 0 for band in ("low", "medium", "high")}
    risk_distribution.update(dict(db.execute(select(latest_active.c.risk_band, func.count()).group_by(latest_active.c.risk_band)).all()))

    churn_rate = churned / eligible if eligible else None
    retention_rate = 1 - churn_rate if churn_rate is not None else None

    revenue_rows = db.execute(
        select(
            Transaction.currency,
            func.sum(Transaction.amount_cents - Transaction.refunded_cents).label("net_revenue_cents"),
        ).where(
            Transaction.organization_id == organization_id,
            Transaction.status.in_(SUCCESSFUL),
            *transaction_filter,
        ).group_by(Transaction.currency)
    ).all()
    trailing_start = now - timedelta(days=365)
    risk_rows = db.execute(
        select(
            Transaction.currency,
            func.sum((Transaction.amount_cents - Transaction.refunded_cents) * latest.c.probability).label("revenue_at_risk_cents"),
        ).join(latest, and_(latest.c.customer_id == Transaction.customer_id, latest.c.rank == 1))
        .where(
            Transaction.organization_id == organization_id,
            Transaction.status.in_(SUCCESSFUL),
            Transaction.purchase_at >= trailing_start,
            *transaction_filter,
        ).group_by(Transaction.currency)
    ).all()
    risk_by_currency = {currency: int(value or 0) for currency, value in risk_rows}
    currency_totals = [
        {"currency": currency, "net_revenue_cents": int(net or 0), "revenue_at_risk_cents": risk_by_currency.get(currency, 0)}
        for currency, net in revenue_rows
    ]
    organization_currency = organization.default_currency
    average_customer_value = int(sum(int(net or 0) for _, net in revenue_rows) / total) if total else None
    return {
        "period": {"start": (now - timedelta(days=inactivity_window)).isoformat(), "end": now.isoformat(), "inactivity_days": inactivity_window},
        "definitions": {
            "churn": f"Active customers with no successful purchase in the last {inactivity_window} days, among customers registered at least {inactivity_window} days ago.",
            "retention": "1 minus the inactivity-based churn rate for the same eligible customer group.",
            "revenue_at_risk": "Trailing 365-day net purchase value multiplied by the latest stored churn probability; grouped by currency.",
            "net_revenue": "Succeeded, partially refunded, and refunded transactions less completed refund amounts; failed, pending, and cancelled transactions excluded.",
            "segment_filter": "When selected, customer metrics and purchase totals use customers currently in the segment. Historical segment membership is not reconstructed.",
        },
        "segment_id": str(segment_id) if segment_id else None,
        "customers": {
            "total": total,
            "active": active,
            "eligible_for_churn_rate": eligible,
            "inactive_churned": churned,
            "at_risk_from_latest_predictions": at_risk,
            "high_risk_from_latest_predictions": high_risk,
            "latest_prediction_risk_distribution": risk_distribution,
            "churn_rate": churn_rate,
            "retention_rate": retention_rate,
        },
        "revenue_by_currency": currency_totals,
        "average_customer_lifetime_value": {"amount_cents": average_customer_value, "currency": organization_currency, "definition": "Historical net successful transaction spend divided by all stored customers, including customers with no successful spend. This is descriptive, not a forecast of future value."},
    }


@router.get("/trends")
def dashboard_trends(
    organization_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    months: int = Query(default=12, ge=3, le=24),
    segment_id: uuid.UUID | None = None,
) -> dict:
    del membership
    customer_scope = _segment_customer_scope(db, organization_id, segment_id)
    customer_filter = [Customer.id.in_(customer_scope)] if customer_scope is not None else []
    transaction_filter = [Transaction.customer_id.in_(customer_scope)] if customer_scope is not None else []
    now = datetime.now(UTC)
    year, month = now.year, now.month
    month_keys = []
    for _ in range(months):
        month_keys.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month, year = 12, year - 1
    month_keys.reverse()
    start_year, start_month = map(int, month_keys[0].split("-"))
    start = datetime(start_year, start_month, 1, tzinfo=UTC)
    organization = db.get(Organization, organization_id)
    dialect = db.get_bind().dialect.name
    month_customer = func.strftime("%Y-%m", Customer.created_at) if dialect == "sqlite" else func.to_char(Customer.created_at, "YYYY-MM")
    month_transaction = func.strftime("%Y-%m", Transaction.purchase_at) if dialect == "sqlite" else func.to_char(Transaction.purchase_at, "YYYY-MM")
    customer_counts = dict(db.execute(select(month_customer, func.count(Customer.id)).where(Customer.organization_id == organization_id, Customer.created_at >= start, Customer.created_at <= now, *customer_filter).group_by(month_customer)).all())
    revenue = func.sum(Transaction.amount_cents - Transaction.refunded_cents)
    revenue_counts = dict(db.execute(select(month_transaction, revenue).where(Transaction.organization_id == organization_id, Transaction.status.in_(SUCCESSFUL), Transaction.purchase_at >= start, Transaction.purchase_at <= now, *transaction_filter).group_by(month_transaction)).all())
    snapshots_by_month = {}
    if segment_id is None:
        snapshots = db.scalars(
            select(AnalyticsSnapshot)
            .where(
                AnalyticsSnapshot.organization_id == organization_id,
                AnalyticsSnapshot.inactivity_days == organization.churn_inactivity_days,
                AnalyticsSnapshot.snapshot_date >= start.date(),
                AnalyticsSnapshot.snapshot_date <= now.date(),
            )
            .order_by(AnalyticsSnapshot.snapshot_date, AnalyticsSnapshot.captured_at)
        ).all()
        snapshots_by_month = {snapshot.snapshot_date.strftime("%Y-%m"): snapshot for snapshot in snapshots}
    churn_history = []
    for key in month_keys:
        snapshot = snapshots_by_month.get(key)
        rate = (
            snapshot.churned_customers / snapshot.eligible_customers
            if snapshot is not None and snapshot.eligible_customers
            else None
        )
        churn_history.append({
            "month": key,
            "eligible_customers": snapshot.eligible_customers if snapshot is not None else None,
            "churned_customers": snapshot.churned_customers if snapshot is not None else None,
            "churn_rate": rate,
            "retention_rate": 1 - rate if rate is not None else None,
        })
    return {
        "months": [
            {
                "month": key,
                "new_customers": int(customer_counts.get(key, 0) or 0),
                "net_revenue_cents": int(revenue_counts.get(key, 0) or 0),
            }
            for key in month_keys
        ],
        "churn_history": churn_history,
        "churn_history_available": any(point["churn_rate"] is not None for point in churn_history),
        "inactivity_days": organization.churn_inactivity_days,
        "currency": organization.default_currency,
        "segment_id": str(segment_id) if segment_id else None,
        "definitions": {
            "new_customers": "Customer records created in the month.",
            "net_revenue": "Succeeded, partially refunded, and refunded transaction amounts less completed refund amounts; pending, failed, and cancelled transactions excluded.",
            "segment_filter": "When selected, customer growth and revenue use current segment members. Past segment membership is not reconstructed; churn history is omitted for segment-filtered views.",
            "churn_retention_history": "Latest daily organization-level snapshot in each month, using the organization's configured inactivity window. Collection begins when the snapshot worker starts; earlier history is not backfilled.",
        },
    }
