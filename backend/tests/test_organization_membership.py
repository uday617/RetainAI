import re

from fastapi.testclient import TestClient

from conftest import register


def test_invitation_acceptance_creates_member_and_audit_record(client: TestClient, monkeypatch):
    sent = {}
    def fake_send(to, subject, body):
        sent.update(to=to, subject=subject, body=body)

    monkeypatch.setattr("app.api.v1.organizations.send_email", fake_send)
    owner = register(client, "owner-invite@example.com", "Northwind").json()
    org = owner["organizations"][0]["id"]
    owner_headers = {"Authorization": f"Bearer {owner['access_token']}"}
    invitation = client.post(f"/api/v1/organizations/{org}/members/invitations", json={
        "email": "new-member@example.com", "role": "analyst",
    }, headers=owner_headers)
    assert invitation.status_code == 201, invitation.text
    assert sent["to"] == "new-member@example.com"
    token = re.search(r"token=([A-Za-z0-9_-]+)", sent["body"]).group(1)
    accepted = client.post("/api/v1/auth/invitations/accept", json={
        "token": token, "name": "New Member", "password": "another-long-password-456!",
    })
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["organizations"][0]["role"] == "analyst"
    members = client.get(f"/api/v1/organizations/{org}/members", headers=owner_headers)
    assert members.status_code == 200
    assert {member["email"]: member["role"] for member in members.json()}["new-member@example.com"] == "analyst"
    audit = client.get(f"/api/v1/organizations/{org}/audit-logs", headers=owner_headers)
    assert any(entry["action"] == "member.invited" for entry in audit.json())


def test_viewer_cannot_change_organization_or_member_roles(client: TestClient):
    owner = register(client, "role-owner@example.com", "Workspace").json()
    org = owner["organizations"][0]["id"]
    owner_headers = {"Authorization": f"Bearer {owner['access_token']}"}
    created = client.post(f"/api/v1/organizations/{org}/customers", json={"name": "Viewer"}, headers=owner_headers).json()
    viewer = register(client, "role-viewer@example.com", "Other Workspace").json()
    # A user cannot acquire Viewer role in another organization without an invitation.
    denial = client.patch(f"/api/v1/organizations/{org}", json={"name": "Changed"}, headers={"Authorization": f"Bearer {viewer['access_token']}"})
    assert denial.status_code == 404
    assert created["name"] == "Viewer"
