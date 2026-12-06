from fastapi.testclient import TestClient

from conftest import register


def test_failed_transactions_are_not_revenue_and_refunds_reduce_net(client: TestClient):
    owner = register(client, "buyer@example.com", "Shop").json()
    org = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    customer = client.post(f"/api/v1/organizations/{org}/customers", json={"name": "Buyer"}, headers=headers).json()
    failed = client.post(f"/api/v1/organizations/{org}/transactions", json={
        "customer_id": customer["id"], "amount_cents": 2500, "currency": "USD", "status": "failed", "purchase_at": "2026-01-01T10:00:00Z",
    }, headers=headers)
    successful = client.post(f"/api/v1/organizations/{org}/transactions", json={
        "customer_id": customer["id"], "amount_cents": 5000, "currency": "USD", "purchase_at": "2026-01-02T10:00:00Z",
    }, headers=headers)
    assert failed.status_code == successful.status_code == 201
    refund = client.post(f"/api/v1/organizations/{org}/transactions/{successful.json()['id']}/refunds", json={"amount_cents": 1200}, headers=headers)
    assert refund.status_code == 200
    assert refund.json()["net_amount_cents"] == 3800
    metrics = client.get(f"/api/v1/organizations/{org}/customers/{customer['id']}", headers=headers).json()
    assert metrics["total_purchases"] == 1
    assert metrics["total_spent_cents"] == 3800


def test_activity_is_scoped_and_event_metadata_is_bounded(client: TestClient):
    owner = register(client, "activity@example.com", "Shop").json()
    org = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    customer = client.post(f"/api/v1/organizations/{org}/customers", json={"name": "Reader"}, headers=headers).json()
    event = client.post(f"/api/v1/organizations/{org}/customers/{customer['id']}/events", json={
        "event_type": "product_view", "occurred_at": "2026-01-02T10:00:00Z", "metadata": {"product": "widget"},
    }, headers=headers)
    assert event.status_code == 201
    assert event.json()["metadata"]["product"] == "widget"
    too_large = client.post(f"/api/v1/organizations/{org}/customers/{customer['id']}/events", json={
        "event_type": "product_view", "occurred_at": "2026-01-02T10:00:00Z", "metadata": {"value": "x" * 17000},
    }, headers=headers)
    assert too_large.status_code == 413


def test_customer_csv_import_reports_duplicates_and_invalid_rows(client: TestClient):
    owner = register(client, "csv-import@example.com", "Import Shop").json()
    org = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    client.post(f"/api/v1/organizations/{org}/customers", json={"name": "Existing", "email": "same@example.com"}, headers=headers)
    csv_content = (
        "name,email,phone,external_id,registered_at\n"
        "New Customer,new@example.com,555-0101,ext-1,2026-01-01T00:00:00Z\n"
        "Duplicate,same@example.com,,,\n"
        "Invalid Email,not-an-email,,,\n"
        ",missing-name@example.com,,,\n"
    )
    response = client.post(
        f"/api/v1/organizations/{org}/customers/import",
        headers=headers,
        files={"file": ("customers.csv", csv_content.encode("utf-8"), "text/csv")},
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "imported": 1,
        "duplicate_rows": 1,
        "errors": [
            {"row": 4, "message": "Email must be a valid email address"},
            {"row": 5, "message": "Name is required"},
        ],
    }
    customers = client.get(f"/api/v1/organizations/{org}/customers", headers=headers).json()
    assert customers["total"] == 2
    notifications = client.get(f"/api/v1/organizations/{org}/notifications", headers=headers).json()
    assert len(notifications) == 1
    assert notifications[0]["notification_type"] == "import_failures"

    updated = client.patch(
        f"/api/v1/organizations/{org}/notifications/preferences",
        json={"import_failures": False},
        headers=headers,
    )
    assert updated.status_code == 200 and updated.json()["import_failures"] is False
    second_import = client.post(
        f"/api/v1/organizations/{org}/customers/import",
        headers=headers,
        files={"file": ("invalid.csv", b"name,email\n,invalid@example.com\n", "text/csv")},
    )
    assert second_import.status_code == 200, second_import.text
    notifications = client.get(f"/api/v1/organizations/{org}/notifications", headers=headers).json()
    assert len(notifications) == 1
