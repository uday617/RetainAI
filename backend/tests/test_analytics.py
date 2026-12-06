from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from conftest import register
from app.models.business import AnalyticsSnapshot
from app.services.analytics_snapshots import capture_daily_analytics_snapshots


def test_dashboard_uses_scoped_purchase_data_and_excludes_failed_transactions(client: TestClient):
    owner = register(client, "analytics@example.com", "Analytics Shop").json()
    org = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    registered = datetime.now(UTC) - timedelta(days=120)
    customer = client.post(f"/api/v1/organizations/{org}/customers", json={
        "name": "Inactive buyer", "registered_at": registered.isoformat(),
    }, headers=headers).json()
    at = (datetime.now(UTC) - timedelta(days=100)).isoformat()
    client.post(f"/api/v1/organizations/{org}/transactions", json={
        "customer_id": customer["id"], "amount_cents": 10000, "currency": "USD", "status": "succeeded", "purchase_at": at,
    }, headers=headers)
    client.post(f"/api/v1/organizations/{org}/transactions", json={
        "customer_id": customer["id"], "amount_cents": 50000, "currency": "USD", "status": "failed", "purchase_at": at,
    }, headers=headers)
    summary = client.get(f"/api/v1/organizations/{org}/analytics/summary", headers=headers)
    assert summary.status_code == 200, summary.text
    data = summary.json()
    assert data["customers"]["inactive_churned"] == 1
    assert data["customers"]["churn_rate"] == 1.0
    assert data["revenue_by_currency"] == [{"currency": "USD", "net_revenue_cents": 10000, "revenue_at_risk_cents": 0}]
    assert data["average_customer_lifetime_value"]["amount_cents"] == 10000
    assert data["customers"]["latest_prediction_risk_distribution"] == {"low": 0, "medium": 0, "high": 0}


def test_transaction_currency_must_match_the_organization_currency(client: TestClient):
    owner = register(client, "currency@example.com", "Euro Shop").json()
    org = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    client.patch(f"/api/v1/organizations/{org}", json={"default_currency": "EUR"}, headers=headers)
    customer = client.post(f"/api/v1/organizations/{org}/customers", json={"name": "Buyer"}, headers=headers).json()
    response = client.post(f"/api/v1/organizations/{org}/transactions", json={
        "customer_id": customer["id"], "amount_cents": 1000, "currency": "USD", "purchase_at": "2026-01-01T00:00:00Z",
    }, headers=headers)
    assert response.status_code == 422


def test_monthly_trends_are_database_backed_and_include_empty_months(client: TestClient):
    owner = register(client, "trends@example.com", "Trends Shop").json()
    org = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    response = client.get(f"/api/v1/organizations/{org}/analytics/trends?months=3", headers=headers)
    assert response.status_code == 200, response.text
    assert len(response.json()["months"]) == 3
    assert response.json()["currency"] == "USD"
    assert all(item["new_customers"] == 0 and item["net_revenue_cents"] == 0 for item in response.json()["months"])
    assert response.json()["churn_history_available"] is False
    assert response.json()["churn_history"][-1]["churn_rate"] is None


def test_daily_churn_snapshots_are_idempotent_and_drive_history(client: TestClient):
    owner = register(client, "snapshot-analytics@example.com", "Snapshot Shop").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    now = datetime.now(UTC).replace(microsecond=0)
    customers = []
    for name, days_ago in (("Recent buyer", 120), ("Lapsed buyer", 120), ("New customer", 20)):
        response = client.post(
            f"/api/v1/organizations/{organization_id}/customers",
            json={"name": name, "registered_at": (now - timedelta(days=days_ago)).isoformat()},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        customers.append(response.json())
    purchase = client.post(
        f"/api/v1/organizations/{organization_id}/transactions",
        json={
            "customer_id": customers[0]["id"],
            "amount_cents": 1000,
            "currency": "USD",
            "purchase_at": (now - timedelta(days=10)).isoformat(),
        },
        headers=headers,
    )
    assert purchase.status_code == 201, purchase.text

    session_factory = client.testing_session_factory
    with session_factory() as db:
        assert capture_daily_analytics_snapshots(db, now) == 1
        assert capture_daily_analytics_snapshots(db, now + timedelta(hours=1)) == 1
        snapshot_count = db.scalar(
            select(func.count(AnalyticsSnapshot.id))
        )
        assert snapshot_count == 1

    history = client.get(
        f"/api/v1/organizations/{organization_id}/analytics/trends",
        params={"months": 3},
        headers=headers,
    )
    assert history.status_code == 200, history.text
    latest = history.json()["churn_history"][-1]
    assert history.json()["churn_history_available"] is True
    assert latest["eligible_customers"] == 2
    assert latest["churned_customers"] == 1
    assert latest["churn_rate"] == 0.5
    assert latest["retention_rate"] == 0.5


def test_churn_history_is_not_leaked_through_a_segment_filter(client: TestClient):
    owner = register(client, "snapshot-segment@example.com", "Snapshot Segment Shop").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    segment = client.post(
        f"/api/v1/organizations/{organization_id}/segments",
        json={"name": "All active", "rule": {"status": "active"}},
        headers=headers,
    ).json()
    response = client.get(
        f"/api/v1/organizations/{organization_id}/analytics/trends",
        params={"months": 3, "segment_id": segment["id"]},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["churn_history_available"] is False
    assert all(point["churn_rate"] is None for point in response.json()["churn_history"])


def test_analytics_segment_filter_uses_current_tenant_membership(client: TestClient):
    owner = register(client, "segment-analytics@example.com", "Segment Shop").json()
    org = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    buyer = client.post(f"/api/v1/organizations/{org}/customers", json={"name": "Segment buyer"}, headers=headers).json()
    client.post(f"/api/v1/organizations/{org}/customers", json={"name": "Other customer"}, headers=headers)
    client.post(f"/api/v1/organizations/{org}/transactions", json={
        "customer_id": buyer["id"], "amount_cents": 2500, "currency": "USD", "purchase_at": datetime.now(UTC).isoformat(),
    }, headers=headers)
    segment = client.post(f"/api/v1/organizations/{org}/segments", json={
        "name": "Spenders", "rule": {"status": "active", "min_total_spend_cents": 1000},
    }, headers=headers).json()
    refreshed = client.post(f"/api/v1/organizations/{org}/segments/{segment['id']}/refresh", headers=headers)
    assert refreshed.status_code == 200 and refreshed.json()["matched"] == 1

    summary = client.get(f"/api/v1/organizations/{org}/analytics/summary", params={"segment_id": segment["id"]}, headers=headers)
    assert summary.status_code == 200, summary.text
    assert summary.json()["customers"]["total"] == 1
    assert summary.json()["revenue_by_currency"] == [{"currency": "USD", "net_revenue_cents": 2500, "revenue_at_risk_cents": 0}]

    trends = client.get(f"/api/v1/organizations/{org}/analytics/trends", params={"months": 3, "segment_id": segment["id"]}, headers=headers)
    assert trends.status_code == 200, trends.text
    assert sum(item["new_customers"] for item in trends.json()["months"]) == 1
    assert sum(item["net_revenue_cents"] for item in trends.json()["months"]) == 2500

    other_owner = register(client, "other-segment-analytics@example.com", "Other Shop").json()
    other_org = other_owner["organizations"][0]["id"]
    other_headers = {"Authorization": f"Bearer {other_owner['access_token']}"}
    other_segment = client.post(f"/api/v1/organizations/{other_org}/segments", json={
        "name": "Private segment", "rule": {"status": "active"},
    }, headers=other_headers).json()
    denied = client.get(f"/api/v1/organizations/{org}/analytics/summary", params={"segment_id": other_segment["id"]}, headers=headers)
    assert denied.status_code == 404
