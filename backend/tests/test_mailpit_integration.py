import json
import os
import re
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import quote
from urllib.request import urlopen

import pytest
from sqlalchemy import select
from fastapi.testclient import TestClient

from app.models.auth import User
from app.models.business import CustomerChannelSubscription, NotificationPreference
from app.services.customer_consent import CONSENT_POLICY_VERSION
from app.services.notification_delivery import add_member_notifications, send_notification_emails
from conftest import register


MAILPIT_URL = os.getenv("MAILPIT_URL", "").rstrip("/")
pytestmark = pytest.mark.skipif(not MAILPIT_URL, reason="Set MAILPIT_URL to run local Mailpit integration tests")


def _configure_mailpit(monkeypatch):
    settings = SimpleNamespace(
        smtp_host="127.0.0.1",
        smtp_port=int(os.getenv("MAILPIT_SMTP_PORT", "1025")),
        smtp_starttls=False,
        smtp_username=None,
        smtp_password=None,
        smtp_from_email="retainai@localhost",
        frontend_url="http://localhost:8080",
        api_v1_prefix="/api/v1",
        app_env="test",
        campaign_email_mode="mailpit",
        campaign_email_max_attempts=3,
        refresh_token_days=14,
    )
    monkeypatch.setattr("app.services.email.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.campaign_delivery.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.customer_consent.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.v1.auth.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.v1.organizations.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.v1.campaigns.mailpit_campaign_delivery_enabled", lambda: True)


def _mailpit_messages():
    with urlopen(f"{MAILPIT_URL}/api/v1/messages", timeout=3) as response:
        return json.load(response).get("messages", [])


def _recipient_addresses(message):
    recipients = message.get("To") or []
    if isinstance(recipients, dict):
        recipients = [recipients]
    return {
        recipient.get("Address", "").lower() if isinstance(recipient, dict) else str(recipient).lower()
        for recipient in recipients
    }


def _captured_message(recipient, subject):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        for message in _mailpit_messages():
            if message.get("Subject") == subject and recipient.lower() in _recipient_addresses(message):
                return message
        time.sleep(0.2)
    pytest.fail(f"Expected message was not captured in Mailpit for subject {subject!r}")


def _message_text(message):
    message_id = message.get("ID") or message.get("id")
    if not message_id:
        pytest.fail("Mailpit returned a message without an ID")
    with urlopen(f"{MAILPIT_URL}/view/{quote(str(message_id), safe='')}.txt", timeout=3) as response:
        return response.read().decode("utf-8")


def test_password_reset_email_is_captured_and_usable(client: TestClient, monkeypatch, caplog):
    _configure_mailpit(monkeypatch)
    email = f"reset-{uuid.uuid4().hex}@example.com"
    register(client, email, "Mailpit Reset Workspace")

    response = client.post("/api/v1/auth/forgot-password", json={"email": email})
    assert response.status_code == 202

    message = _captured_message(email, "Reset your RetainAI password")
    token_match = re.search(r"token=([A-Za-z0-9_-]+)", _message_text(message))
    assert token_match is not None, "Captured reset email should contain its one-time link"
    reset = client.post(
        "/api/v1/auth/reset-password",
        json={"token": token_match.group(1), "password": "new-long-password-789!"},
    )
    assert reset.status_code == 204
    assert token_match.group(1) not in caplog.text


def test_organization_invitation_email_is_captured_and_usable(client: TestClient, monkeypatch, caplog):
    _configure_mailpit(monkeypatch)
    invited_email = f"invite-{uuid.uuid4().hex}@example.com"
    owner = register(client, f"owner-{uuid.uuid4().hex}@example.com", "Mailpit Invite Workspace").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}

    invitation = client.post(
        f"/api/v1/organizations/{organization_id}/members/invitations",
        json={"email": invited_email, "role": "analyst"},
        headers=headers,
    )
    assert invitation.status_code == 201

    message = _captured_message(invited_email, "Join Mailpit Invite Workspace on RetainAI")
    token_match = re.search(r"token=([A-Za-z0-9_-]+)", _message_text(message))
    assert token_match is not None, "Captured invitation email should contain its one-time link"
    accepted = client.post(
        "/api/v1/auth/invitations/accept",
        json={"token": token_match.group(1), "name": "Invited Member", "password": "new-long-password-789!"},
    )
    assert accepted.status_code == 201
    assert token_match.group(1) not in caplog.text


def test_opted_in_workspace_notification_email_is_captured(client: TestClient, monkeypatch):
    _configure_mailpit(monkeypatch)
    email = f"notification-{uuid.uuid4().hex}@example.com"
    registered = register(client, email, "Mailpit Notification Workspace").json()
    organization_id = uuid.UUID(registered["organizations"][0]["id"])

    with client.testing_session_factory() as db:
        user = db.scalar(select(User).where(User.email == email))
        db.add(NotificationPreference(
            organization_id=organization_id,
            user_id=user.id,
            preferences={"email_alerts": True},
        ))
        db.flush()
        emails = add_member_notifications(
            db,
            organization_id,
            "campaign_completed",
            "Mailpit notification test",
            "This workspace notification was captured locally.",
        )
        assert len(emails) == 1
        db.commit()
        send_notification_emails(emails)

    message = _captured_message(email, "RetainAI: Mailpit notification test")
    assert message.get("Subject") == "RetainAI: Mailpit notification test"


def test_campaign_email_is_captured_by_mailpit_with_scoped_unsubscribe(client: TestClient, monkeypatch, caplog):
    _configure_mailpit(monkeypatch)
    email = f"campaign-{uuid.uuid4().hex}@example.com"
    registered = register(client, f"owner-{uuid.uuid4().hex}@example.com", "Mailpit Campaign Workspace").json()
    organization_id = registered["organizations"][0]["id"]
    organization_uuid = uuid.UUID(organization_id)
    headers = {"Authorization": f"Bearer {registered['access_token']}"}
    customer = client.post(
        f"/api/v1/organizations/{organization_id}/customers",
        json={"name": "Campaign Subscriber", "email": email},
        headers=headers,
    ).json()
    segment = client.post(
        f"/api/v1/organizations/{organization_id}/segments",
        json={"name": "Campaign subscribers", "rule": {"status": "active"}},
        headers=headers,
    ).json()
    client.post(
        f"/api/v1/organizations/{organization_id}/segments/{segment['id']}/refresh",
        headers=headers,
    )
    campaign = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns",
        json={
            "name": "Consent Marketing",
            "objective": "Share a relevant update",
            "segment_id": segment["id"],
            "channel": "email",
        },
        headers=headers,
    ).json()

    with client.testing_session_factory() as db:
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == organization_uuid,
            CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
        ))
        subscription.consent_status = "subscribed"
        subscription.consented_at = datetime.now(UTC)
        subscription.consent_source = "customer_self_service"
        subscription.policy_version = CONSENT_POLICY_VERSION
        db.commit()

    campaign_id = campaign["id"]
    launched = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    )
    assert launched.status_code == 200
    delivered = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver",
        headers=headers,
    )
    assert delivered.status_code == 200, delivered.text
    assert delivered.json()["accepted_by_smtp"] == 1
    assert delivered.json()["delivery_confirmed"] is False

    message = _captured_message(email, "Consent Marketing: an update from Mailpit Campaign Workspace")
    message_id = message.get("ID") or message.get("id")
    assert message_id
    with urlopen(f"{MAILPIT_URL}/api/v1/message/{quote(str(message_id), safe='')}", timeout=3) as response:
        details = json.load(response)
    unsubscribe_header = details.get("ListUnsubscribe")
    assert unsubscribe_header
    header_value = unsubscribe_header[0] if isinstance(unsubscribe_header, list) else unsubscribe_header
    token_match = re.search(r"#token=([A-Za-z0-9_-]+)", str(header_value))
    assert token_match is not None
    assert "ListUnsubscribePost" not in details
    assert "Unsubscribe" in details.get("Text", "")
    token = token_match.group(1)
    assert token not in caplog.text

    unsubscribed = client.post("/api/v1/public/unsubscribe", json={"token": token})
    assert unsubscribed.status_code == 200
    analytics = client.get(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/analytics",
        headers=headers,
    ).json()
    assert analytics["accepted"] == 1
    assert analytics["delivered"] == 0
