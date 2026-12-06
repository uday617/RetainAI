from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from conftest import register


def test_segment_refresh_uses_safe_rules_and_records_membership_history(client: TestClient):
    auth = register(client, "segments@example.com", "Segments Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    customer = client.post(
        f"/api/v1/organizations/{organization_id}/customers",
        json={"name": "Quiet Customer", "registered_at": (datetime.now(UTC) - timedelta(days=100)).isoformat()},
        headers=headers,
    ).json()
    created = client.post(
        f"/api/v1/organizations/{organization_id}/segments",
        json={"name": "Inactive for 60 days", "rule": {"inactive_days_at_least": 60}},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    segment_id = created.json()["id"]
    refreshed = client.post(f"/api/v1/organizations/{organization_id}/segments/{segment_id}/refresh", headers=headers)
    assert refreshed.status_code == 200
    assert refreshed.json()["matched"] == 1
    members = client.get(f"/api/v1/organizations/{organization_id}/segments/{segment_id}/members", headers=headers)
    assert [item["id"] for item in members.json()["items"]] == [customer["id"]]


def test_segment_rules_reject_unsupported_fields_and_cross_tenant_access(client: TestClient):
    owner = register(client, "segments-owner@example.com", "One").json()
    stranger = register(client, "segments-stranger@example.com", "Two").json()
    org_id = owner["organizations"][0]["id"]
    path = f"/api/v1/organizations/{org_id}/segments"
    denied = client.get(path, headers={"Authorization": f"Bearer {stranger['access_token']}"})
    bad_rule = client.post(path, json={"name": "Unsafe", "rule": {"sql": "DROP TABLE customers"}}, headers={"Authorization": f"Bearer {owner['access_token']}"})
    assert denied.status_code == 404
    assert bad_rule.status_code == 422
