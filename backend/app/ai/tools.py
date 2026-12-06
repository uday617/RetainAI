import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.api.v1.analytics import dashboard_summary
from app.models.auth import Membership
from app.models.business import Campaign, CampaignRecipient, Customer, Prediction, Transaction
from app.ai.providers import Intent

SUCCESSFUL = ("succeeded", "partially_refunded", "refunded")


def answer_intent(db: Session, organization_id: uuid.UUID, intent: Intent) -> dict:
    if intent.name == "churn_summary":
        result = dashboard_summary(organization_id, db, None, intent.inactivity_days or 90)
        customer = result["customers"]
        return {"answer": f"The inactivity-based churn rate is {customer['churn_rate']:.1%}. {customer['inactive_churned']} of {customer['eligible_for_churn_rate']} eligible customers had no successful purchase in the last {result['period']['inactivity_days']} days." if customer["churn_rate"] is not None else "There are not enough eligible customers to calculate an inactivity-based churn rate yet.", "evidence": {"customers": customer, "window_days": result["period"]["inactivity_days"], "definition": result["definitions"]["churn"]}}

    if intent.name == "high_risk":
        latest = select(Prediction.customer_id.label("customer_id"), Prediction.probability.label("probability"), Prediction.risk_band.label("risk_band"), Prediction.model_version.label("model_version"), func.row_number().over(partition_by=Prediction.customer_id, order_by=(Prediction.predicted_at.desc(), Prediction.id.desc())).label("position")).where(Prediction.organization_id == organization_id).subquery()
        rows = db.execute(select(Customer.id, Customer.name, latest.c.probability, latest.c.model_version).join(latest, latest.c.customer_id == Customer.id).where(Customer.organization_id == organization_id, Customer.status == "active", latest.c.position == 1, latest.c.risk_band == "high").order_by(latest.c.probability.desc(), Customer.id).limit(10)).all()
        return {"answer": f"I found {len(rows)} high-risk customers with stored predictions." if rows else "There are no stored high-risk predictions for this organization yet. Run a registered model first.", "evidence": {"customers": [{"id": str(row.id), "name": row.name, "probability": float(row.probability), "model_version": row.model_version} for row in rows], "note": "Scores are model estimates, not proof of churn."}}

    if intent.name == "inactive_customers":
        days = intent.inactivity_days or 60
        cutoff = datetime.now(UTC) - timedelta(days=days)
        latest_purchase = select(Transaction.customer_id.label("customer_id"), func.max(Transaction.purchase_at).label("last_purchase")).where(Transaction.organization_id == organization_id, Transaction.status.in_(SUCCESSFUL)).group_by(Transaction.customer_id).subquery()
        last_activity = func.coalesce(latest_purchase.c.last_purchase, Customer.registered_at, Customer.created_at)
        rows = db.execute(select(Customer.id, Customer.name, Customer.email, last_activity.label("last_purchase_at")).outerjoin(latest_purchase, latest_purchase.c.customer_id == Customer.id).where(Customer.organization_id == organization_id, Customer.status == "active", last_activity < cutoff).order_by(last_activity, Customer.id).limit(25)).all()
        return {"answer": f"I found {len(rows)} active customers with no successful purchase in at least {days} days (showing at most 25).", "evidence": {"window_days": days, "customers": [{"id": str(row.id), "name": row.name, "email": row.email, "last_purchase_at": row.last_purchase_at.isoformat() if row.last_purchase_at else None} for row in rows]}}

    if intent.name == "high_value":
        paid = Transaction.status.in_(SUCCESSFUL)
        spend = func.sum(case((paid, Transaction.amount_cents - Transaction.refunded_cents), else_=0)).label("spend_cents")
        rows = db.execute(select(Customer.id, Customer.name, spend, func.max(Transaction.currency).label("currency")).join(Transaction, and_(Transaction.organization_id == Customer.organization_id, Transaction.customer_id == Customer.id)).where(Customer.organization_id == organization_id, Customer.status == "active").group_by(Customer.id).order_by(spend.desc(), Customer.id).limit(10)).all()
        return {"answer": f"Here are the top {len(rows)} active customers by recorded net transaction value." if rows else "There are no successful transactions to rank yet.", "evidence": {"customers": [{"id": str(row.id), "name": row.name, "net_spend_cents": int(row.spend_cents or 0), "currency": row.currency} for row in rows], "definition": "Successful transaction amount less recorded refunds. Mixed currencies are not combined."}}

    if intent.name == "campaign_performance":
        campaigns = db.scalars(select(Campaign).where(Campaign.organization_id == organization_id).order_by(Campaign.created_at.desc()).limit(10)).all()
        statuses = db.execute(select(CampaignRecipient.campaign_id, CampaignRecipient.status, func.count(CampaignRecipient.id)).where(CampaignRecipient.organization_id == organization_id, CampaignRecipient.campaign_id.in_([item.id for item in campaigns])).group_by(CampaignRecipient.campaign_id, CampaignRecipient.status)).all() if campaigns else []
        counts_by_campaign: dict[uuid.UUID, dict[str, int]] = {}
        for campaign_id, recipient_status, count in statuses:
            counts_by_campaign.setdefault(campaign_id, {})[recipient_status] = int(count)
        results = []
        for campaign in campaigns:
            counts = counts_by_campaign.get(campaign.id, {})
            total = sum(counts.values())
            converted = counts.get("responded", 0) + counts.get("redeemed", 0)
            results.append({"campaign_id": str(campaign.id), "name": campaign.name, "status": "active" if campaign.status == "running" else campaign.status, "targeted": total, "queued": counts.get("queued", 0), "delivered": counts.get("delivered", 0), "bounced": counts.get("bounced", 0), "responded": counts.get("responded", 0), "redeemed": counts.get("redeemed", 0), "observed_response_rate": converted / total if total else None})
        return {"answer": f"I found {len(results)} recent campaigns and their observed recipient statuses." if results else "There are no campaigns yet.", "evidence": {"campaigns": results, "note": "Observed responses do not establish that a campaign caused retention."}}

    return {"answer": "I can answer questions about churn or retention rate, high-risk customers, customers inactive for a number of days, campaign performance, and highest net spend. I could not map this question safely to one of those data tools.", "evidence": {"available_tools": ["churn_summary", "high_risk", "inactive_customers", "campaign_performance", "high_value"]}}
