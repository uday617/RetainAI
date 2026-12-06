import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from fastapi.testclient import TestClient

from app.models.auth import AuditLog
from app.models.business import (
    Customer,
    CustomerChannelSubscription,
    CustomerConsentEvent,
    CustomerEmailActionToken,
)
from app.services.customer_consent import (
    CONSENT_POLICY_VERSION,
    hash_action_token,
    is_marketing_email_eligible,
)
from conftest import register


def _create_customer(client: TestClient, organization_id: str, headers: dict, email: str | None = None):
    response = client.post(
        f"/api/v1/organizations/{organization_id}/customers",
        json={"name": "Consent Test Customer", "email": email},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _capture_email(monkeypatch):
    sent = []
    monkeypatch.setattr("app.api.v1.customer_consent.email_is_configured", lambda: True)
    monkeypatch.setattr(
        "app.api.v1.customer_consent.send_email",
        lambda recipient, subject, body: sent.append((recipient, subject, body)),
    )
    return sent


def _token_from_message(message: str) -> str:
    match = re.search(r"#token=([A-Za-z0-9_-]+)", message)
    assert match is not None
    return match.group(1)


def _staff_consent_body():
    return {
        "source": "external_form",
        "occurred_at": datetime.now(UTC).isoformat(),
        "policy_version": CONSENT_POLICY_VERSION,
        "evidence_reference": "form-record-4821",
    }


def test_new_imported_and_legacy_customers_have_unknown_consent(client: TestClient):
    owner = register(client, "consent-owner@example.com", "Consent Workspace").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}

    created = _create_customer(client, organization_id, headers, "new-customer@example.com")
    imported = client.post(
        f"/api/v1/organizations/{organization_id}/customers/import",
        headers=headers,
        files={"file": ("customers.csv", "name,email\nImported,imported@example.com\n", "text/csv")},
    )
    assert imported.status_code == 200
    imported_customer = client.get(
        f"/api/v1/organizations/{organization_id}/customers",
        headers=headers,
    ).json()["items"]
    imported_id = next(item["id"] for item in imported_customer if item["email"] == "imported@example.com")

    with client.testing_session_factory() as db:
        legacy = Customer(
            organization_id=uuid.UUID(organization_id),
            name="Legacy Customer",
            email="legacy-customer@example.com",
            status="active",
        )
        db.add(legacy)
        db.commit()
        legacy_id = legacy.id

    for customer_id in (created["id"], imported_id, str(legacy_id)):
        response = client.get(
            f"/api/v1/organizations/{organization_id}/customers/{customer_id}/marketing-consent",
            headers=headers,
        )
        assert response.status_code == 200
        assert response.json()["consent_status"] == "unknown"
        assert response.json()["delivery_status"] == "unknown"


def test_double_opt_in_hashes_tokens_and_unsubscribe_is_idempotent(client: TestClient, monkeypatch, caplog):
    sent = _capture_email(monkeypatch)
    owner = register(client, "double-optin-owner@example.com", "Double Opt-in Workspace").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    email = "subscriber@example.com"
    customer = _create_customer(client, organization_id, headers, email)

    requested = client.post(
        f"/api/v1/public/organizations/{organization_id}/marketing-opt-in",
        json={"email": email, "agree_to_marketing": True},
    )
    assert requested.status_code == 202
    assert len(sent) == 1
    confirmation_token = _token_from_message(sent[0][2])
    assert confirmation_token not in caplog.text

    with client.testing_session_factory() as db:
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == uuid.UUID(organization_id),
            CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
        ))
        action_token = db.scalar(select(CustomerEmailActionToken).where(
            CustomerEmailActionToken.customer_id == uuid.UUID(customer["id"]),
            CustomerEmailActionToken.action == "opt_in_confirmation",
        ))
        assert subscription.consent_status == "pending"
        assert action_token.token_hash == hash_action_token(confirmation_token)
        assert action_token.token_hash != confirmation_token

    confirmed = client.post("/api/v1/public/marketing-opt-in/confirm", json={"token": confirmation_token})
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "subscribed"
    unsubscribe_token = _token_from_message(sent[1][2])
    assert confirmation_token not in caplog.text
    assert unsubscribe_token not in caplog.text

    repeated_confirmation = client.post(
        "/api/v1/public/marketing-opt-in/confirm",
        json={"token": confirmation_token},
    )
    assert repeated_confirmation.status_code == 400

    first_unsubscribe = client.post("/api/v1/public/unsubscribe", json={"token": unsubscribe_token})
    repeated_unsubscribe = client.post("/api/v1/public/unsubscribe", json={"token": unsubscribe_token})
    assert first_unsubscribe.status_code == repeated_unsubscribe.status_code == 200
    assert repeated_unsubscribe.json()["status"] == "unsubscribed"

    with client.testing_session_factory() as db:
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == uuid.UUID(organization_id),
            CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
        ))
        withdrawals = db.scalars(select(CustomerConsentEvent).where(
            CustomerConsentEvent.customer_id == uuid.UUID(customer["id"]),
            CustomerConsentEvent.event_type == "consent_withdrawn",
        )).all()
        assert subscription.consent_status == "unsubscribed"
        assert len(withdrawals) == 1


def test_resubscription_requires_a_new_confirmation(client: TestClient, monkeypatch):
    sent = _capture_email(monkeypatch)
    owner = register(client, "resubscribe-owner@example.com", "Resubscribe Workspace").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    email = "resubscriber@example.com"
    customer = _create_customer(client, organization_id, headers, email)

    client.post(
        f"/api/v1/public/organizations/{organization_id}/marketing-opt-in",
        json={"email": email, "agree_to_marketing": True},
    )
    old_confirmation = _token_from_message(sent[0][2])
    client.post("/api/v1/public/marketing-opt-in/confirm", json={"token": old_confirmation})
    unsubscribe_token = _token_from_message(sent[1][2])
    client.post("/api/v1/public/unsubscribe", json={"token": unsubscribe_token})

    staff_grant = client.post(
        f"/api/v1/organizations/{organization_id}/customers/{customer['id']}/marketing-consent/staff-record",
        json=_staff_consent_body(),
        headers=headers,
    )
    assert staff_grant.status_code == 409

    requested = client.post(
        f"/api/v1/public/organizations/{organization_id}/marketing-opt-in",
        json={"email": email, "agree_to_marketing": True},
    )
    assert requested.status_code == 202
    second_confirmation = _token_from_message(sent[2][2])
    with client.testing_session_factory() as db:
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
        ))
        assert subscription.consent_status == "pending"
    assert client.post(
        "/api/v1/public/marketing-opt-in/confirm",
        json={"token": second_confirmation},
    ).status_code == 200


def test_invalid_expired_and_revoked_tokens_are_rejected(client: TestClient, monkeypatch):
    sent = _capture_email(monkeypatch)
    owner = register(client, "token-owner@example.com", "Token Workspace").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    customer = _create_customer(client, organization_id, headers, "token-customer@example.com")

    assert client.post(
        "/api/v1/public/marketing-opt-in/confirm",
        json={"token": "x" * 40},
    ).status_code == 400

    expired_token = "expired-test-token-with-sufficient-length"
    with client.testing_session_factory() as db:
        db.add(CustomerEmailActionToken(
            organization_id=uuid.UUID(organization_id),
            customer_id=uuid.UUID(customer["id"]),
            action="opt_in_confirmation",
            token_hash=hash_action_token(expired_token),
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        ))
        db.commit()
    assert client.post(
        "/api/v1/public/marketing-opt-in/confirm",
        json={"token": expired_token},
    ).status_code == 400

    client.post(
        f"/api/v1/public/organizations/{organization_id}/marketing-opt-in",
        json={"email": "token-customer@example.com", "agree_to_marketing": True},
    )
    active_token = _token_from_message(sent[0][2])
    updated = client.patch(
        f"/api/v1/organizations/{organization_id}/customers/{customer['id']}",
        json={"email": "changed-address@example.com"},
        headers=headers,
    )
    assert updated.status_code == 200
    assert client.post(
        "/api/v1/public/marketing-opt-in/confirm",
        json={"token": active_token},
    ).status_code == 400
    consent = client.get(
        f"/api/v1/organizations/{organization_id}/customers/{customer['id']}/marketing-consent",
        headers=headers,
    )
    assert consent.json()["consent_status"] == "unknown"


def test_public_token_is_scoped_to_its_customer_organization(client: TestClient, monkeypatch):
    sent = _capture_email(monkeypatch)
    owner_one = register(client, "tenant-one-owner@example.com", "Tenant One").json()
    owner_two = register(client, "tenant-two-owner@example.com", "Tenant Two").json()
    org_one = owner_one["organizations"][0]["id"]
    org_two = owner_two["organizations"][0]["id"]
    headers_one = {"Authorization": f"Bearer {owner_one['access_token']}"}
    headers_two = {"Authorization": f"Bearer {owner_two['access_token']}"}
    shared_email = "same-customer@example.com"
    customer_one = _create_customer(client, org_one, headers_one, shared_email)
    customer_two = _create_customer(client, org_two, headers_two, shared_email)

    client.post(
        f"/api/v1/public/organizations/{org_one}/marketing-opt-in",
        json={"email": shared_email, "agree_to_marketing": True},
    )
    token_one = _token_from_message(sent[0][2])
    client.post("/api/v1/public/marketing-opt-in/confirm", json={"token": token_one})
    unsubscribe_token_one = _token_from_message(sent[1][2])

    staff_record = client.post(
        f"/api/v1/organizations/{org_two}/customers/{customer_two['id']}/marketing-consent/staff-record",
        json=_staff_consent_body(),
        headers=headers_two,
    )
    assert staff_record.status_code == 200
    client.post("/api/v1/public/unsubscribe", json={"token": unsubscribe_token_one})

    consent_one = client.get(
        f"/api/v1/organizations/{org_one}/customers/{customer_one['id']}/marketing-consent",
        headers=headers_one,
    ).json()
    consent_two = client.get(
        f"/api/v1/organizations/{org_two}/customers/{customer_two['id']}/marketing-consent",
        headers=headers_two,
    ).json()
    assert consent_one["consent_status"] == "unsubscribed"
    assert consent_two["consent_status"] == "subscribed"


def test_staff_consent_requires_verifiable_evidence_and_is_audited(client: TestClient):
    owner = register(client, "staff-consent-owner@example.com", "Staff Consent Workspace").json()
    organization_id = owner["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {owner['access_token']}"}
    customer = _create_customer(client, organization_id, headers, "staff-consent@example.com")
    endpoint = f"/api/v1/organizations/{organization_id}/customers/{customer['id']}/marketing-consent/staff-record"

    invalid = client.post(endpoint, json={"source": "external_form"}, headers=headers)
    assert invalid.status_code == 422
    saved = client.post(endpoint, json=_staff_consent_body(), headers=headers)
    assert saved.status_code == 200
    assert saved.json()["consent_status"] == "subscribed"
    assert saved.json()["consent_source"] == "external_form"

    events = client.get(
        f"/api/v1/organizations/{organization_id}/customers/{customer['id']}/marketing-consent/events",
        headers=headers,
    )
    assert events.status_code == 200
    assert events.json()[0]["event_type"] == "consent_recorded"
    assert events.json()[0]["evidence_reference"] == "form-record-4821"

    with client.testing_session_factory() as db:
        audit = db.scalar(select(AuditLog).where(
            AuditLog.organization_id == uuid.UUID(organization_id),
            AuditLog.action == "customer.marketing_consent_recorded",
        ))
        assert audit is not None


def test_marketing_eligibility_requires_consent_and_valid_active_customer():
    customer = Customer(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        name="Eligibility Customer",
        email="eligible@example.com",
        status="active",
    )
    subscription = CustomerChannelSubscription(
        organization_id=customer.organization_id,
        customer_id=customer.id,
        channel="email",
        purpose="marketing",
        consent_status="unknown",
        delivery_status="unknown",
    )
    assert not is_marketing_email_eligible(customer, subscription)
    subscription.consent_status = "subscribed"
    subscription.consented_at = datetime.now(UTC)
    subscription.consent_source = "external_form"
    subscription.policy_version = CONSENT_POLICY_VERSION
    assert is_marketing_email_eligible(customer, subscription)
    subscription.delivery_status = "hard_bounced"
    assert not is_marketing_email_eligible(customer, subscription)
