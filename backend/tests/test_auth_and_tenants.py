from fastapi.testclient import TestClient

from conftest import register


def test_registration_creates_owner_and_uses_http_only_refresh_cookie(client: TestClient):
    response = register(client, "owner@example.com", "Northwind")
    payload = response.json()
    assert payload["access_token"]
    assert "refresh_token" not in payload
    assert payload["organizations"][0]["role"] == "owner"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "retainai_refresh=" in cookie


def test_duplicate_email_is_rejected(client: TestClient):
    register(client, "same@example.com", "First")
    response = client.post("/api/v1/auth/register", json={
        "name": "Same", "email": "same@example.com", "password": "Long-test-password-123!", "organization_name": "Second",
    })
    assert response.status_code == 409


def test_refresh_rotates_cookie_and_logout_revokes_it(client: TestClient):
    response = register(client, "refresh@example.com", "Workspace")
    old_cookie = client.cookies.get("retainai_refresh")
    refreshed = client.post("/api/v1/auth/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"] != response.json()["access_token"]
    assert client.cookies.get("retainai_refresh") != old_cookie
    headers = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 204
    assert client.post("/api/v1/auth/refresh").status_code == 401


def test_organization_data_is_isolated_between_accounts(client: TestClient):
    first = register(client, "first@example.com", "First Org").json()
    second = register(client, "second@example.com", "Second Org").json()
    first_org = first["organizations"][0]["id"]
    second_org = second["organizations"][0]["id"]

    created = client.post(
        f"/api/v1/organizations/{first_org}/customers",
        json={"name": "A Customer", "email": "customer@example.com"},
        headers={"Authorization": f"Bearer {first['access_token']}"},
    )
    assert created.status_code == 201, created.text
    customer_id = created.json()["id"]

    second_headers = {"Authorization": f"Bearer {second['access_token']}"}
    detail = client.get(f"/api/v1/organizations/{second_org}/customers/{customer_id}", headers=second_headers)
    listing = client.get(f"/api/v1/organizations/{second_org}/customers", headers=second_headers)
    cross_org_path = client.get(f"/api/v1/organizations/{first_org}/customers/{customer_id}", headers=second_headers)
    assert detail.status_code == 404
    assert listing.json()["items"] == []
    assert cross_org_path.status_code == 404
    export = client.get(f"/api/v1/organizations/{first_org}/customers/export", headers={"Authorization": f"Bearer {first['access_token']}"})
    cross_org_export = client.get(f"/api/v1/organizations/{first_org}/customers/export", headers=second_headers)
    assert export.status_code == 200 and "A Customer" in export.text
    assert cross_org_export.status_code == 404


def test_customer_csv_import_validates_emails_and_export_neutralizes_formulas(client: TestClient):
    owner = register(client, "csv@example.com", "CSV Org").json()
    org_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    payload = b"name,email\n=1+1,valid@example.com\nBad email,not-an-email\nDuplicate,valid@example.com\n"
    imported = client.post(f"/api/v1/organizations/{org_id}/customers/import", files={"file": ("customers.csv", payload, "text/csv")}, headers=headers)
    assert imported.status_code == 200, imported.text
    assert imported.json()["imported"] == 1 and imported.json()["duplicate_rows"] == 1
    assert imported.json()["errors"] == [{"row": 3, "message": "Email must be a valid email address"}]
    exported = client.get(f"/api/v1/organizations/{org_id}/customers/export", headers=headers)
    assert "'=1+1" in exported.text


def test_notification_preferences_are_user_and_organization_scoped(client: TestClient):
    first = register(client, "notify-one@example.com", "Notify One").json()
    second = register(client, "notify-two@example.com", "Notify Two").json()
    org_id = first["organizations"][0]["id"]
    first_headers = {"Authorization": f"Bearer {first['access_token']}"}
    second_headers = {"Authorization": f"Bearer {second['access_token']}"}
    path = f"/api/v1/organizations/{org_id}/notifications/preferences"
    defaults = client.get(path, headers=first_headers)
    assert defaults.status_code == 200 and defaults.json()["high_risk_customers"] is True
    updated = client.patch(path, json={"high_risk_customers": False}, headers=first_headers)
    assert updated.status_code == 200 and updated.json()["high_risk_customers"] is False
    denied = client.get(path, headers=second_headers)
    assert denied.status_code == 404
