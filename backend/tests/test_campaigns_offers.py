from datetime import UTC, datetime, timedelta
import re
import smtplib
from types import SimpleNamespace
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.models.business import (
    CampaignBounceEvent,
    CampaignDeliveryAttempt,
    CampaignExperimentAssignment,
    CampaignRecipient,
    Customer,
    CustomerChannelSubscription,
    CustomerEmailActionToken,
    Offer,
    OfferRedemption,
    SegmentMembership,
    Transaction,
)
from app.services.campaign_delivery import (
    claim_next_campaign_recipient,
    mailpit_campaign_delivery_enabled,
    verify_campaign_recipient_before_send,
)
from app.services.customer_consent import CONSENT_POLICY_VERSION
from app.services.campaign_bounces import record_campaign_bounce
from app.services.campaign_experiments import deterministic_assignment_bucket
from conftest import register


def setup_customer_segment_campaign(client: TestClient):
    auth = register(client, "campaigns@example.com", "Campaign Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    customer = client.post(f"/api/v1/organizations/{organization_id}/customers", json={"name": "Customer One"}, headers=headers).json()
    segment = client.post(f"/api/v1/organizations/{organization_id}/segments", json={"name": "All active", "rule": {"status": "active"}}, headers=headers).json()
    assert client.post(f"/api/v1/organizations/{organization_id}/segments/{segment['id']}/refresh", headers=headers).status_code == 200
    campaign = client.post(f"/api/v1/organizations/{organization_id}/campaigns", json={"name": "Welcome back", "objective": "Encourage a return purchase", "segment_id": segment["id"]}, headers=headers)
    assert campaign.status_code == 201, campaign.text
    return organization_id, headers, customer, campaign.json()


def setup_subscribed_email_campaign(client: TestClient, email: str):
    auth = register(client, f"owner-{uuid.uuid4().hex}@example.com", "Email Delivery Co").json()
    organization_id = auth["organizations"][0]["id"]
    organization_uuid = uuid.UUID(organization_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    customer = client.post(
        f"/api/v1/organizations/{organization_id}/customers",
        json={"name": "Subscribed Customer", "email": email},
        headers=headers,
    ).json()
    segment = client.post(
        f"/api/v1/organizations/{organization_id}/segments",
        json={"name": "Delivery audience", "rule": {"status": "active"}},
        headers=headers,
    ).json()
    client.post(
        f"/api/v1/organizations/{organization_id}/segments/{segment['id']}/refresh",
        headers=headers,
    )
    campaign = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns",
        json={
            "name": "Local delivery test",
            "objective": "Share a relevant retention offer",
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
    return organization_id, organization_uuid, headers, customer, campaign


def setup_randomized_email_campaign(client: TestClient, subscribed_count: int = 24):
    auth = register(
        client,
        f"experiment-{uuid.uuid4().hex}@example.com",
        "Experiment Co",
    ).json()
    organization_id = auth["organizations"][0]["id"]
    organization_uuid = uuid.UUID(organization_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    customers = []
    for index in range(subscribed_count + 2):
        response = client.post(
            f"/api/v1/organizations/{organization_id}/customers",
            json={
                "name": f"Experiment customer {index}",
                "email": f"experiment-customer-{index}-{uuid.uuid4().hex}@example.com",
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        customers.append(response.json())
    segment = client.post(
        f"/api/v1/organizations/{organization_id}/segments",
        json={"name": "Experiment audience", "rule": {"status": "active"}},
        headers=headers,
    ).json()
    refreshed = client.post(
        f"/api/v1/organizations/{organization_id}/segments/{segment['id']}/refresh",
        headers=headers,
    )
    assert refreshed.status_code == 200, refreshed.text
    campaign = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns",
        json={
            "name": "Randomized retention campaign",
            "objective": "Measure retention outcomes against a randomized control",
            "segment_id": segment["id"],
            "channel": "email",
        },
        headers=headers,
    )
    assert campaign.status_code == 201, campaign.text

    now = datetime.now(UTC)
    with client.testing_session_factory() as db:
        for customer in customers[:subscribed_count]:
            subscription = db.scalar(select(CustomerChannelSubscription).where(
                CustomerChannelSubscription.organization_id == organization_uuid,
                CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
                CustomerChannelSubscription.channel == "email",
                CustomerChannelSubscription.purpose == "marketing",
            ))
            assert subscription is not None
            subscription.consent_status = "subscribed"
            subscription.consented_at = now
            subscription.consent_source = "customer_self_service"
            subscription.policy_version = CONSENT_POLICY_VERSION
        db.commit()
    return organization_id, organization_uuid, headers, customers, campaign.json()


def seed_with_both_variants(customer_ids, control_percentage=50):
    for seed_number in range(1, 100):
        seed = seed_number.to_bytes(32, "big").hex()
        variants = {
            deterministic_assignment_bucket(seed, uuid.UUID(customer_id))
            < control_percentage * 100
            for customer_id in customer_ids
        }
        if len(variants) == 2:
            return seed
    raise AssertionError("Could not find a deterministic seed with both variants")


def configure_mailpit_delivery(monkeypatch, sender):
    settings = SimpleNamespace(
        app_env="development",
        campaign_email_mode="mailpit",
        campaign_email_max_attempts=2,
        smtp_host="127.0.0.1",
        smtp_port=1025,
        smtp_starttls=False,
        smtp_username=None,
        smtp_password=None,
        smtp_from_email="retainai@localhost",
        frontend_url="http://localhost:5173",
        customer_soft_bounce_threshold=2,
        jwt_secret_key=SimpleNamespace(
            get_secret_value=lambda: "test-email-fingerprint-secret",
        ),
    )
    monkeypatch.setattr("app.services.campaign_delivery.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.customer_consent.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.campaign_bounces.get_settings", lambda: settings)
    monkeypatch.setattr("app.services.campaign_delivery.send_email", sender)
    return settings


def create_accepted_delivery(client: TestClient, monkeypatch, email: str):
    configure_mailpit_delivery(monkeypatch, lambda *args, **kwargs: None)
    monkeypatch.setattr("app.api.v1.campaigns.mailpit_campaign_delivery_enabled", lambda: True)
    organization_id, organization_uuid, headers, customer, campaign = setup_subscribed_email_campaign(client, email)
    campaign_id = uuid.UUID(campaign["id"])
    launched = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    )
    assert launched.status_code == 200
    delivered = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver",
        headers=headers,
    )
    assert delivered.status_code == 200
    with client.testing_session_factory() as db:
        recipient = db.scalar(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.customer_id == uuid.UUID(customer["id"]),
        ))
        attempt = db.scalar(select(CampaignDeliveryAttempt).where(
            CampaignDeliveryAttempt.organization_id == organization_uuid,
            CampaignDeliveryAttempt.campaign_recipient_id == recipient.id,
        ))
        assert attempt.recipient_email_fingerprint
        return organization_id, organization_uuid, headers, customer, campaign, recipient.id, attempt.attempt_number


def test_campaign_launch_queues_recipients_without_claiming_delivery(client: TestClient):
    organization_id, headers, _, campaign = setup_customer_segment_campaign(client)
    launched = client.post(f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/launch", headers=headers)
    assert launched.status_code == 200, launched.text
    assert launched.json() == {
        "campaign_id": campaign["id"],
        "status": "active",
        "queued": 1,
        "eligible": 1,
        "excluded": 0,
        "delivery_confirmed": False,
    }
    analytics = client.get(f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/analytics", headers=headers).json()
    assert analytics["queued"] == 1 and analytics["delivered"] == 0
    assert analytics["eligible"] == 1 and analytics["excluded"] == 0
    assert analytics["offer_attributed_revenue_cents"] == 0
    assert analytics["offer_attributed_transaction_count"] == 0
    assert analytics["incremental_revenue_cents"] is None


def test_randomized_campaign_assigns_only_consented_customers_and_never_queues_controls(
    client: TestClient,
    monkeypatch,
):
    organization_id, organization_uuid, headers, customers, campaign = setup_randomized_email_campaign(client)
    subscribed_ids = [customer["id"] for customer in customers[:24]]
    seed = seed_with_both_variants(subscribed_ids)
    monkeypatch.setattr("app.api.v1.campaigns.new_randomization_seed", lambda: seed)
    campaign_id = uuid.UUID(campaign["id"])
    url = f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/experiment"
    experiment = client.post(
        url,
        json={"control_percentage": 50, "outcome_window_days": 30},
        headers=headers,
    )
    assert experiment.status_code == 201, experiment.text
    assert experiment.json()["control_percentage"] == 50
    duplicate = client.post(
        url,
        json={"control_percentage": 20, "outcome_window_days": 14},
        headers=headers,
    )
    assert duplicate.status_code == 409

    launched = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    )
    assert launched.status_code == 200, launched.text
    assert launched.json()["excluded"] == 2
    assert launched.json()["control_assigned"] > 0
    assert launched.json()["treatment_assigned"] > 0
    duplicate_launch = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    )
    assert duplicate_launch.status_code == 409

    assignment_response = client.get(
        f"{url}/assignments",
        headers=headers,
    )
    assert assignment_response.status_code == 200
    assignments = assignment_response.json()
    assert len(assignments) == 24
    treatment_ids = {
        row["customer_id"] for row in assignments if row["variant"] == "treatment"
    }
    control_rows = [row for row in assignments if row["variant"] == "control"]
    control_ids = {row["customer_id"] for row in control_rows}
    assert treatment_ids.isdisjoint(control_ids)
    assert set(subscribed_ids) == treatment_ids | control_ids
    assert not {customer["id"] for customer in customers[24:]} & (treatment_ids | control_ids)
    assert len({row["customer_id"] for row in assignments}) == len(assignments)
    assert all(
        row["assignment_bucket"] == deterministic_assignment_bucket(seed, uuid.UUID(row["customer_id"]))
        for row in assignments
    )

    with client.testing_session_factory() as db:
        recipient_ids = set(db.scalars(select(CampaignRecipient.customer_id).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
        )).all())
        assert recipient_ids == {uuid.UUID(customer_id) for customer_id in treatment_ids}
        treatment_claim = claim_next_campaign_recipient(db, organization_uuid, campaign_id)
        assert treatment_claim is not None
        assert verify_campaign_recipient_before_send(
            db,
            organization_uuid,
            campaign_id,
            treatment_claim.recipient_id,
            treatment_claim.claim_token,
        ) is not None
        treatment_recipient = db.get(CampaignRecipient, treatment_claim.recipient_id)
        treatment_recipient.status = "sent"
        treatment_recipient.claim_token = None
        treatment_recipient.claimed_at = None
        treatment_recipient.claim_expires_at = None
        for recipient in db.scalars(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
        )).all():
            recipient.status = "sent"
        rogue_control = control_rows[0]
        db.add(CampaignRecipient(
            organization_id=organization_uuid,
            campaign_id=campaign_id,
            customer_id=uuid.UUID(rogue_control["customer_id"]),
            status="queued",
            idempotency_key=f"{campaign_id}:{rogue_control['customer_id']}",
        ))
        db.commit()
        rogue_id = db.scalar(select(CampaignRecipient.id).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.customer_id == uuid.UUID(rogue_control["customer_id"]),
        ))
        claim = claim_next_campaign_recipient(db, organization_uuid, campaign_id)
        assert claim is None
        rogue_recipient = db.get(CampaignRecipient, rogue_id)
        assert rogue_recipient.status == "suppressed"
        assert rogue_recipient.suppression_reason == "experiment_control"

    second_auth = register(
        client,
        f"other-tenant-{uuid.uuid4().hex}@example.com",
        "Other Tenant",
    ).json()
    other_headers = {"Authorization": f"Bearer {second_auth['access_token']}"}
    other_organization_id = second_auth["organizations"][0]["id"]
    hidden = client.get(
        f"/api/v1/organizations/{other_organization_id}/campaigns/{campaign_id}/experiment",
        headers=other_headers,
    )
    assert hidden.status_code == 404


def test_campaign_experiment_reports_lift_only_after_complete_outcome_coverage(client: TestClient, monkeypatch):
    organization_id, organization_uuid, headers, customers, campaign = setup_randomized_email_campaign(
        client,
        subscribed_count=18,
    )
    subscribed_ids = [customer["id"] for customer in customers[:18]]
    seed = seed_with_both_variants(subscribed_ids)
    monkeypatch.setattr("app.api.v1.campaigns.new_randomization_seed", lambda: seed)
    campaign_id = uuid.UUID(campaign["id"])
    base_url = f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}"
    experiment = client.post(
        f"{base_url}/experiment",
        json={"control_percentage": 50, "outcome_window_days": 30},
        headers=headers,
    )
    assert experiment.status_code == 201, experiment.text
    launched = client.post(f"{base_url}/launch", headers=headers)
    assert launched.status_code == 200, launched.text

    with client.testing_session_factory() as db:
        assignments = db.scalars(select(CampaignExperimentAssignment).where(
            CampaignExperimentAssignment.organization_id == organization_uuid,
            CampaignExperimentAssignment.campaign_id == campaign_id,
        )).all()
        assert {assignment.variant for assignment in assignments} == {"treatment", "control"}
        outcome_start = datetime.now(UTC) - timedelta(days=40)
        for assignment in assignments:
            assignment.assigned_at = outcome_start
        treatment_customer_id = next(
            assignment.customer_id for assignment in assignments if assignment.variant == "treatment"
        )
        db.add(Transaction(
            organization_id=organization_uuid,
            customer_id=treatment_customer_id,
            amount_cents=5000,
            refunded_cents=0,
            currency="USD",
            status="succeeded",
            purchase_at=datetime.now(UTC) - timedelta(days=20),
        ))
        for recipient in db.scalars(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
        )).all():
            recipient.status = "sent"
        db.commit()

    completed = client.post(f"{base_url}/complete", headers=headers)
    assert completed.status_code == 200, completed.text
    report_response = client.get(
        f"{base_url}/experiment/report?assumed_control_retention_rate=0.40&minimum_detectable_effect_percentage_points=10",
        headers=headers,
    )
    assert report_response.status_code == 200, report_response.text
    unavailable = report_response.json()
    assert unavailable["outcome_data_available"] is False
    assert unavailable["incremental_retention_lift_percentage_points"] is None
    assert unavailable["incremental_revenue_cents"] is None
    assert unavailable["treatment"]["retention_rate"] is None
    assert unavailable["retention_statistics"] is None
    assert unavailable["retention_sample_size_plan"]["status"] == "below_target"
    assert unavailable["retention_sample_size_plan"]["recommended_control"] > 0

    too_early = client.post(
        f"{base_url}/experiment/outcome-coverage",
        json={
            "complete_through": (datetime.now(UTC) - timedelta(days=20)).isoformat(),
            "source": "transaction ledger",
        },
        headers=headers,
    )
    assert too_early.status_code == 409
    coverage = client.post(
        f"{base_url}/experiment/outcome-coverage",
        json={
            "complete_through": datetime.now(UTC).isoformat(),
            "source": "transaction ledger",
        },
        headers=headers,
    )
    assert coverage.status_code == 200, coverage.text

    report_response = client.get(
        f"{base_url}/experiment/report?assumed_control_retention_rate=0.40&minimum_detectable_effect_percentage_points=10",
        headers=headers,
    )
    report = report_response.json()
    treatment_count = report["treatment"]["assigned"]
    assert report["outcome_data_available"] is True
    assert report["treatment"]["retained"] == 1
    assert report["control"]["retained"] == 0
    assert report["incremental_retention_lift_percentage_points"] == round(100 / treatment_count, 2)
    assert report["revenue_currency"] == "USD"
    assert report["incremental_revenue_cents"] == 5000
    assert report["retention_statistics"]["significance_status"] == "insufficient_expected_counts"
    assert report["retention_statistics"]["p_value"] is None
    assert report["retention_sample_size_plan"]["status"] == "below_target"

    analytics = client.get(f"{base_url}/analytics", headers=headers).json()
    assert analytics["offer_attributed_revenue_cents"] == 0
    assert analytics["incremental_revenue_cents"] is None
    assert analytics["experiment_incremental_revenue_cents"] == 5000


def test_randomized_experiments_require_email_campaigns(client: TestClient):
    organization_id, headers, _, campaign = setup_customer_segment_campaign(client)
    response = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/experiment",
        json={"control_percentage": 10, "outcome_window_days": 30},
        headers=headers,
    )
    assert response.status_code == 409


def test_campaign_analytics_attributes_only_unambiguous_offer_linked_net_revenue(client: TestClient):
    organization_id, headers, customer, campaign = setup_customer_segment_campaign(client)
    organization_uuid = uuid.UUID(organization_id)
    other_customer = client.post(
        f"/api/v1/organizations/{organization_id}/customers",
        json={"name": "Unrelated customer"},
        headers=headers,
    ).json()
    second_campaign = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns",
        json={
            "name": "Second offer campaign",
            "objective": "Test cross-campaign ambiguity",
            "segment_id": campaign["segment_id"],
        },
        headers=headers,
    ).json()
    now = datetime.now(UTC)

    def create_transaction(amount, status="succeeded"):
        response = client.post(
            f"/api/v1/organizations/{organization_id}/transactions",
            json={
                "customer_id": customer["id"],
                "amount_cents": amount,
                "currency": "USD",
                "status": status,
                "purchase_at": now.isoformat(),
            },
            headers=headers,
        )
        assert response.status_code == 201, response.text
        return response.json()

    full_price = create_transaction(5000)
    refunded = create_transaction(8000)
    ambiguous = create_transaction(10000)
    failed = create_transaction(7000, status="failed")
    unlinked = create_transaction(9000)
    refund_result = client.post(
        f"/api/v1/organizations/{organization_id}/transactions/{refunded['id']}/refunds",
        json={"amount_cents": 3000},
        headers=headers,
    )
    assert refund_result.status_code == 200

    with client.testing_session_factory() as db:
        offers = {}
        for campaign_id, code in (
            (campaign["id"], "DIRECT-A"),
            (campaign["id"], "DIRECT-B"),
            (second_campaign["id"], "DIRECT-C"),
        ):
            offer = Offer(
                organization_id=organization_uuid,
                campaign_id=uuid.UUID(campaign_id),
                code=code,
                name="Attribution test offer",
                discount_type="fixed",
                discount_value=100,
                currency="USD",
                starts_at=now - timedelta(days=1),
                expires_at=now + timedelta(days=1),
            )
            db.add(offer)
            db.flush()
            offers[code] = offer
        db.add_all([
            OfferRedemption(
                organization_id=organization_uuid,
                offer_id=offers["DIRECT-A"].id,
                customer_id=uuid.UUID(customer["id"]),
                transaction_id=uuid.UUID(full_price["id"]),
                discount_cents=100,
            ),
            OfferRedemption(
                organization_id=organization_uuid,
                offer_id=offers["DIRECT-B"].id,
                customer_id=uuid.UUID(customer["id"]),
                transaction_id=uuid.UUID(full_price["id"]),
                discount_cents=100,
            ),
            OfferRedemption(
                organization_id=organization_uuid,
                offer_id=offers["DIRECT-A"].id,
                customer_id=uuid.UUID(customer["id"]),
                transaction_id=uuid.UUID(refunded["id"]),
                discount_cents=100,
            ),
            OfferRedemption(
                organization_id=organization_uuid,
                offer_id=offers["DIRECT-A"].id,
                customer_id=uuid.UUID(customer["id"]),
                transaction_id=uuid.UUID(ambiguous["id"]),
                discount_cents=100,
            ),
            OfferRedemption(
                organization_id=organization_uuid,
                offer_id=offers["DIRECT-C"].id,
                customer_id=uuid.UUID(customer["id"]),
                transaction_id=uuid.UUID(ambiguous["id"]),
                discount_cents=100,
            ),
            OfferRedemption(
                organization_id=organization_uuid,
                offer_id=offers["DIRECT-A"].id,
                customer_id=uuid.UUID(customer["id"]),
                transaction_id=uuid.UUID(failed["id"]),
                discount_cents=100,
            ),
            OfferRedemption(
                organization_id=organization_uuid,
                offer_id=offers["DIRECT-A"].id,
                customer_id=uuid.UUID(other_customer["id"]),
                transaction_id=uuid.UUID(unlinked["id"]),
                discount_cents=100,
            ),
        ])
        db.commit()

    analytics = client.get(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/analytics",
        headers=headers,
    )
    assert analytics.status_code == 200, analytics.text
    assert analytics.json()["offer_attributed_revenue_cents"] == 10000
    assert analytics.json()["offer_attributed_transaction_count"] == 2
    assert analytics.json()["ambiguous_transactions_excluded"] == 1
    assert analytics.json()["revenue_currency"] == "USD"
    assert analytics.json()["incremental_revenue_cents"] is None
    assert "does not establish campaign-caused revenue" in analytics.json()["incremental_revenue_note"]

    other_analytics = client.get(
        f"/api/v1/organizations/{organization_id}/campaigns/{second_campaign['id']}/analytics",
        headers=headers,
    )
    assert other_analytics.status_code == 200, other_analytics.text
    assert other_analytics.json()["offer_attributed_revenue_cents"] == 0
    assert other_analytics.json()["offer_attributed_transaction_count"] == 0
    assert other_analytics.json()["ambiguous_transactions_excluded"] == 1


def test_email_campaign_suppresses_ineligible_customers_and_reports_reasons(client: TestClient):
    auth = register(client, "email-campaigns@example.com", "Email Campaign Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    customers = {}
    for key, email in (
        ("eligible", "eligible@example.com"),
        ("unknown", "unknown@example.com"),
        ("pending", "pending@example.com"),
        ("unsubscribed", "unsubscribed@example.com"),
        ("missing", None),
        ("invalid", "invalid@example.com"),
        ("bounced", "bounced@example.com"),
        ("archived", "archived@example.com"),
    ):
        response = client.post(
            f"/api/v1/organizations/{organization_id}/customers",
            json={"name": key.title(), "email": email},
            headers=headers,
        )
        assert response.status_code == 201, response.text
        customers[key] = response.json()

    segment_response = client.post(
        f"/api/v1/organizations/{organization_id}/segments",
        json={"name": "Email audience", "rule": {"status": "active"}},
        headers=headers,
    )
    assert segment_response.status_code == 201
    segment_id = segment_response.json()["id"]
    assert client.post(
        f"/api/v1/organizations/{organization_id}/segments/{segment_id}/refresh",
        headers=headers,
    ).status_code == 200

    with client.testing_session_factory() as db:
        now = datetime.now(UTC)
        for key, consent_status, delivery_status in (
            ("eligible", "subscribed", "unknown"),
            ("pending", "pending", "unknown"),
            ("unsubscribed", "unsubscribed", "unknown"),
            ("bounced", "subscribed", "hard_bounced"),
        ):
            customer_id = uuid.UUID(customers[key]["id"])
            subscription = db.scalar(select(CustomerChannelSubscription).where(
                CustomerChannelSubscription.organization_id == uuid.UUID(organization_id),
                CustomerChannelSubscription.customer_id == customer_id,
            ))
            subscription.consent_status = consent_status
            subscription.delivery_status = delivery_status
            subscription.consented_at = now if consent_status == "subscribed" else None
            subscription.consent_source = "customer_self_service" if consent_status == "subscribed" else None
            subscription.policy_version = CONSENT_POLICY_VERSION if consent_status == "subscribed" else None
            subscription.unsubscribed_at = now if consent_status == "unsubscribed" else None
        db.get(Customer, uuid.UUID(customers["invalid"]["id"])).email = "not-an-email"
        db.get(Customer, uuid.UUID(customers["archived"]["id"])).status = "archived"
        db.add(SegmentMembership(
            organization_id=uuid.UUID(organization_id),
            segment_id=uuid.UUID(segment_id),
            customer_id=uuid.UUID(customers["archived"]["id"]),
        ))
        db.commit()

    campaign_response = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns",
        json={
            "name": "Email-only win-back",
            "objective": "Invite opted-in customers back",
            "segment_id": segment_id,
            "channel": "email",
        },
        headers=headers,
    )
    assert campaign_response.status_code == 201, campaign_response.text
    campaign_id = campaign_response.json()["id"]
    launched = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    )
    assert launched.status_code == 200, launched.text
    assert launched.json()["eligible"] == 1
    assert launched.json()["excluded"] == 7

    analytics = client.get(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/analytics",
        headers=headers,
    ).json()
    assert analytics["targeted"] == 8
    assert analytics["eligible"] == 1
    assert analytics["excluded"] == 7
    assert analytics["suppressed_by_reason"] == {
        "archived_customer": 1,
        "consent_pending": 1,
        "consent_unknown": 1,
        "hard_bounced": 1,
        "invalid_email": 1,
        "missing_email": 1,
        "unsubscribed": 1,
    }
    with client.testing_session_factory() as db:
        recipients = db.scalars(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == uuid.UUID(organization_id),
            CampaignRecipient.campaign_id == uuid.UUID(campaign_id),
        )).all()
        assert len(recipients) == 8
        assert all(recipient.idempotency_key for recipient in recipients)


def test_email_campaign_claim_is_tenant_scoped_idempotent_and_rechecks_consent(client: TestClient):
    auth = register(client, "claim-campaign@example.com", "Claim Campaign Co").json()
    organization_id = auth["organizations"][0]["id"]
    organization_uuid = uuid.UUID(organization_id)
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    customer_response = client.post(
        f"/api/v1/organizations/{organization_id}/customers",
        json={"name": "Claim Customer", "email": "claim@example.com"},
        headers=headers,
    )
    customer_id = uuid.UUID(customer_response.json()["id"])
    segment = client.post(
        f"/api/v1/organizations/{organization_id}/segments",
        json={"name": "Claim audience", "rule": {"status": "active"}},
        headers=headers,
    ).json()
    client.post(
        f"/api/v1/organizations/{organization_id}/segments/{segment['id']}/refresh",
        headers=headers,
    )
    campaign = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns",
        json={
            "name": "Claim test",
            "objective": "Verify just-in-time eligibility",
            "segment_id": segment["id"],
            "channel": "email",
        },
        headers=headers,
    ).json()
    with client.testing_session_factory() as db:
        now = datetime.now(UTC)
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == organization_uuid,
            CustomerChannelSubscription.customer_id == customer_id,
        ))
        subscription.consent_status = "subscribed"
        subscription.consented_at = now
        subscription.consent_source = "customer_self_service"
        subscription.policy_version = CONSENT_POLICY_VERSION
        db.commit()

    campaign_id = uuid.UUID(campaign["id"])
    assert client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    ).status_code == 200

    with client.testing_session_factory() as db:
        assert claim_next_campaign_recipient(
            db,
            uuid.uuid4(),
            campaign_id,
        ) is None
        claim = claim_next_campaign_recipient(db, organization_uuid, campaign_id)
        assert claim is not None
        assert claim.email == "claim@example.com"
        assert claim_next_campaign_recipient(db, organization_uuid, campaign_id) is None
        with client.testing_session_factory() as concurrent_db:
            concurrent_claim = claim_next_campaign_recipient(
                concurrent_db,
                organization_uuid,
                campaign_id,
            )
            assert concurrent_claim is None

    with client.testing_session_factory() as db:
        db.get(Customer, customer_id).email = "updated@example.com"
        db.commit()
        refreshed_claim = verify_campaign_recipient_before_send(
            db,
            organization_uuid,
            campaign_id,
            claim.recipient_id,
            claim.claim_token,
        )
        assert refreshed_claim is not None
        assert refreshed_claim.email == "updated@example.com"

        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == organization_uuid,
            CustomerChannelSubscription.customer_id == customer_id,
        ))
        subscription.consent_status = "unsubscribed"
        subscription.unsubscribed_at = datetime.now(UTC)
        db.commit()
        assert verify_campaign_recipient_before_send(
            db,
            organization_uuid,
            campaign_id,
            claim.recipient_id,
            claim.claim_token,
        ) is None
        recipient = db.get(CampaignRecipient, claim.recipient_id)
        assert recipient.status == "suppressed"
        assert recipient.suppression_reason == "unsubscribed"


def test_mailpit_delivery_records_smtp_acceptance_and_unsubscribe_headers(client: TestClient, monkeypatch, caplog):
    sent = []

    def capture_email(recipient, subject, body, *, html_body=None, headers=None):
        sent.append({
            "recipient": recipient,
            "subject": subject,
            "body": body,
            "html_body": html_body,
            "headers": headers,
        })

    configure_mailpit_delivery(monkeypatch, capture_email)
    monkeypatch.setattr("app.api.v1.campaigns.mailpit_campaign_delivery_enabled", lambda: True)
    organization_id, organization_uuid, headers, customer, campaign = setup_subscribed_email_campaign(
        client,
        "mailpit-customer@example.com",
    )
    campaign_id = uuid.UUID(campaign["id"])
    assert client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    ).status_code == 200

    response = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "campaign_id": str(campaign_id),
        "attempted": 1,
        "accepted_by_smtp": 1,
        "suppressed": 0,
        "failed": 0,
        "retry_scheduled": 0,
        "delivery_confirmed": False,
    }
    assert len(sent) == 1
    assert sent[0]["recipient"] == "mailpit-customer@example.com"
    assert "List-Unsubscribe" in sent[0]["headers"]
    assert "List-Unsubscribe-Post" not in sent[0]["headers"]
    assert "Unsubscribe" in sent[0]["html_body"]
    token_match = re.search(r"#token=([A-Za-z0-9_-]+)", sent[0]["headers"]["List-Unsubscribe"])
    assert token_match is not None
    token = token_match.group(1)
    assert token not in caplog.text

    with client.testing_session_factory() as db:
        recipient = db.scalar(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.customer_id == uuid.UUID(customer["id"]),
        ))
        attempt = db.scalar(select(CampaignDeliveryAttempt).where(
            CampaignDeliveryAttempt.organization_id == organization_uuid,
            CampaignDeliveryAttempt.campaign_recipient_id == recipient.id,
        ))
        action_token = db.scalar(select(CustomerEmailActionToken).where(
            CustomerEmailActionToken.organization_id == organization_uuid,
            CustomerEmailActionToken.customer_id == uuid.UUID(customer["id"]),
            CustomerEmailActionToken.action == "unsubscribe",
        ))
        assert recipient.status == "accepted"
        assert recipient.accepted_at is not None
        assert attempt.outcome == "accepted"
        assert attempt.smtp_accepted_at is not None
        assert action_token.token_hash != token

    analytics = client.get(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/analytics",
        headers=headers,
    ).json()
    assert analytics["accepted"] == 1
    assert analytics["delivered"] == 0
    assert analytics["delivery_attempts"] == 1
    assert analytics["delivery_attempts_by_outcome"] == {"accepted": 1}


def test_campaign_retries_only_known_transient_rejections_and_stops_at_limit(client: TestClient, monkeypatch, caplog):
    sends = []

    def temporary_rejection(*args, **kwargs):
        sends.append(args[0])
        raise smtplib.SMTPDataError(451, b"private temporary response token=do-not-log")

    configure_mailpit_delivery(monkeypatch, temporary_rejection)
    monkeypatch.setattr("app.api.v1.campaigns.mailpit_campaign_delivery_enabled", lambda: True)
    organization_id, organization_uuid, headers, customer, campaign = setup_subscribed_email_campaign(
        client,
        "retry-customer@example.com",
    )
    campaign_id = uuid.UUID(campaign["id"])
    client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    )

    first = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver",
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json()["retry_scheduled"] == 1
    assert first.json()["delivery_confirmed"] is False
    with client.testing_session_factory() as db:
        recipient = db.scalar(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.customer_id == uuid.UUID(customer["id"]),
        ))
        assert recipient.status == "queued"
        assert recipient.attempt_count == 1
        recipient.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()

    second = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver",
        headers=headers,
    )
    assert second.status_code == 200
    assert second.json()["failed"] == 1
    assert second.json()["retry_scheduled"] == 0
    assert len(sends) == 2
    assert "private temporary response" not in caplog.text
    assert "do-not-log" not in caplog.text
    with client.testing_session_factory() as db:
        recipient = db.scalar(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.customer_id == uuid.UUID(customer["id"]),
        ))
        attempts = db.scalars(select(CampaignDeliveryAttempt).where(
            CampaignDeliveryAttempt.organization_id == organization_uuid,
            CampaignDeliveryAttempt.campaign_recipient_id == recipient.id,
        ).order_by(CampaignDeliveryAttempt.attempt_number)).all()
        assert recipient.status == "failed"
        assert recipient.attempt_count == 2
        assert [attempt.outcome for attempt in attempts] == ["retryable_failure", "terminal_failure"]


def test_ambiguous_smtp_failure_is_not_retried(client: TestClient, monkeypatch):
    sends = []

    def ambiguous_failure(*args, **kwargs):
        sends.append(args[0])
        raise smtplib.SMTPServerDisconnected("connection lost after message transmission")

    configure_mailpit_delivery(monkeypatch, ambiguous_failure)
    monkeypatch.setattr("app.api.v1.campaigns.mailpit_campaign_delivery_enabled", lambda: True)
    organization_id, organization_uuid, headers, customer, campaign = setup_subscribed_email_campaign(
        client,
        "ambiguous-customer@example.com",
    )
    campaign_id = uuid.UUID(campaign["id"])
    client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/launch",
        headers=headers,
    )

    response = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["failed"] == 1
    assert response.json()["retry_scheduled"] == 0
    again = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign_id}/deliver",
        headers=headers,
    )
    assert again.status_code == 200
    assert again.json()["attempted"] == 0
    assert len(sends) == 1
    with client.testing_session_factory() as db:
        recipient = db.scalar(select(CampaignRecipient).where(
            CampaignRecipient.organization_id == organization_uuid,
            CampaignRecipient.campaign_id == campaign_id,
            CampaignRecipient.customer_id == uuid.UUID(customer["id"]),
        ))
        assert recipient.status == "failed"
        assert recipient.last_error == "smtp_outcome_unknown"
        attempt = db.scalar(select(CampaignDeliveryAttempt).where(
            CampaignDeliveryAttempt.organization_id == organization_uuid,
            CampaignDeliveryAttempt.campaign_recipient_id == recipient.id,
        ))
        assert attempt.outcome == "outcome_unknown"


def test_campaign_delivery_gate_rejects_production_and_nonlocal_smtp(monkeypatch):
    settings = SimpleNamespace(
        app_env="production",
        campaign_email_mode="mailpit",
        smtp_host="mailpit",
        smtp_port=1025,
        smtp_starttls=False,
        smtp_from_email="retainai@localhost",
    )
    monkeypatch.setattr("app.services.campaign_delivery.get_settings", lambda: settings)
    assert mailpit_campaign_delivery_enabled() is False

    settings.app_env = "development"
    settings.smtp_host = "smtp.example.net"
    assert mailpit_campaign_delivery_enabled() is False


def test_campaign_bounce_events_are_idempotent_and_suppress_after_soft_threshold(client: TestClient, monkeypatch):
    organization_id, organization_uuid, headers, customer, campaign, recipient_id, attempt_number = (
        create_accepted_delivery(client, monkeypatch, "soft-bounce@example.com")
    )
    now = datetime.now(UTC)

    with client.testing_session_factory() as db:
        first = record_campaign_bounce(
            db, organization_uuid, recipient_id, attempt_number,
            "TestProvider", "event-soft-1", "soft_bounce", now,
        )
        assert first is not None and first.applied and not first.duplicate
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == organization_uuid,
            CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
        ))
        assert subscription.soft_bounce_count == 1
        assert subscription.delivery_status == "unknown"
        db.commit()

        duplicate = record_campaign_bounce(
            db, organization_uuid, recipient_id, attempt_number,
            "testprovider", "event-soft-1", "soft_bounce", now,
        )
        assert duplicate is not None and duplicate.duplicate
        assert subscription.soft_bounce_count == 1

        second = record_campaign_bounce(
            db, organization_uuid, recipient_id, attempt_number,
            "testprovider", "event-soft-2", "soft_bounce", now,
        )
        assert second is not None and second.delivery_status == "soft_bounced"
        recipient = db.get(CampaignRecipient, recipient_id)
        assert recipient.status == "bounced"
        db.commit()

    analytics = client.get(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/analytics",
        headers=headers,
    )
    assert analytics.status_code == 200
    assert analytics.json()["bounced"] == 1


def test_hard_and_invalid_bounces_suppress_and_preserve_consent_audit(client: TestClient, monkeypatch):
    _, organization_uuid, _, customer, _, recipient_id, attempt_number = create_accepted_delivery(
        client, monkeypatch, "permanent-bounce@example.com",
    )
    with client.testing_session_factory() as db:
        for event_id, event_type, expected_status in (
            ("event-hard", "hard_bounce", "hard_bounced"),
            ("event-invalid", "invalid_email", "invalid"),
        ):
            result = record_campaign_bounce(
                db, organization_uuid, recipient_id, attempt_number,
                "testprovider", event_id, event_type, datetime.now(UTC),
            )
            assert result is not None and result.delivery_status == expected_status
            db.flush()
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == organization_uuid,
            CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
        ))
        assert subscription.consent_status == "subscribed"
        assert subscription.delivery_status == "invalid"
        events = db.scalars(select(CampaignBounceEvent).where(
            CampaignBounceEvent.organization_id == organization_uuid,
            CampaignBounceEvent.campaign_recipient_id == recipient_id,
        )).all()
        assert len(events) == 2


def test_old_email_bounce_is_stale_and_cross_tenant_bounce_is_hidden(client: TestClient, monkeypatch):
    organization_id, organization_uuid, headers, customer, _, recipient_id, attempt_number = create_accepted_delivery(
        client, monkeypatch, "old-address@example.com",
    )
    updated = client.patch(
        f"/api/v1/organizations/{organization_id}/customers/{customer['id']}",
        json={"email": "new-address@example.com"},
        headers=headers,
    )
    assert updated.status_code == 200

    other_org = register(client, "other-tenant@example.com", "Other Bounce Tenant").json()["organizations"][0]["id"]
    with client.testing_session_factory() as db:
        assert record_campaign_bounce(
            db, uuid.UUID(other_org), recipient_id, attempt_number,
            "testprovider", "cross-tenant-event", "hard_bounce", datetime.now(UTC),
        ) is None
        stale = record_campaign_bounce(
            db, organization_uuid, recipient_id, attempt_number,
            "testprovider", "old-address-event", "hard_bounce", datetime.now(UTC),
        )
        assert stale is not None and not stale.applied
        subscription = db.scalar(select(CustomerChannelSubscription).where(
            CustomerChannelSubscription.organization_id == organization_uuid,
            CustomerChannelSubscription.customer_id == uuid.UUID(customer["id"]),
        ))
        assert subscription.consent_status == "unknown"
        assert subscription.delivery_status == "unknown"
        assert db.scalar(select(CampaignBounceEvent).where(
            CampaignBounceEvent.organization_id == uuid.UUID(other_org),
        ).limit(1)) is None


def test_offer_validates_and_redeems_with_deterministic_limits(client: TestClient):
    organization_id, headers, customer, campaign = setup_customer_segment_campaign(client)
    launched = client.post(f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/launch", headers=headers)
    assert launched.status_code == 200
    now = datetime.now(UTC)
    transaction = client.post(f"/api/v1/organizations/{organization_id}/transactions", json={"customer_id": customer["id"], "amount_cents": 5000, "currency": "USD", "purchase_at": now.isoformat()}, headers=headers)
    assert transaction.status_code == 201, transaction.text
    assert client.get(f"/api/v1/organizations/{organization_id}/transactions/{transaction.json()['id']}", headers=headers).status_code == 200
    offer = client.post(f"/api/v1/organizations/{organization_id}/offers", json={"campaign_id": campaign["id"], "code": "SAVE10", "name": "Ten percent off", "discount_type": "percent", "discount_value": 10, "currency": "USD", "starts_at": (now - timedelta(days=1)).isoformat(), "expires_at": (now + timedelta(days=2)).isoformat(), "max_redemptions": 1}, headers=headers)
    assert offer.status_code == 201, offer.text
    params = {"customer_id": customer["id"], "transaction_id": transaction.json()["id"]}
    checked = client.post(f"/api/v1/organizations/{organization_id}/offers/{offer.json()['id']}/validate", params=params, headers=headers)
    assert checked.json() == {"eligible": True, "reason": None, "discount_cents": 500}
    redeemed = client.post(f"/api/v1/organizations/{organization_id}/offers/{offer.json()['id']}/redeem", params=params, headers=headers)
    assert redeemed.status_code == 200 and redeemed.json()["discount_cents"] == 500
    rejected = client.post(f"/api/v1/organizations/{organization_id}/offers/{offer.json()['id']}/redeem", params=params, headers=headers)
    assert rejected.status_code == 409


def test_campaign_complete_and_cancel_emit_preference_scoped_notifications(client: TestClient):
    organization_id, headers, _, campaign = setup_customer_segment_campaign(client)
    launched = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/launch",
        headers=headers,
    )
    assert launched.status_code == 200

    completed = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/complete",
        headers=headers,
    )
    assert completed.status_code == 200
    assert completed.json()["status"] == "completed"

    notifications = client.get(
        f"/api/v1/organizations/{organization_id}/notifications",
        headers=headers,
    )
    assert notifications.status_code == 200
    assert any(
        item["notification_type"] in {"system_events", "campaign_completed"}
        for item in notifications.json()
    )

    second_campaign = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns",
        json={"name": "Cancelled follow-up", "objective": "Stop outreach", "segment_id": campaign["segment_id"]},
        headers=headers,
    )
    assert second_campaign.status_code == 201
    cancelled = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{second_campaign.json()['id']}/cancel",
        headers=headers,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"


def test_campaign_completion_notification_honors_preference_opt_out(client: TestClient):
    organization_id, headers, _, campaign = setup_customer_segment_campaign(client)
    preferences = client.patch(
        f"/api/v1/organizations/{organization_id}/notifications/preferences",
        json={"campaign_completed": False, "system_events": False},
        headers=headers,
    )
    assert preferences.status_code == 200
    assert preferences.json()["campaign_completed"] is False
    assert preferences.json()["system_events"] is False

    launched = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/launch",
        headers=headers,
    )
    assert launched.status_code == 200
    completed = client.post(
        f"/api/v1/organizations/{organization_id}/campaigns/{campaign['id']}/complete",
        headers=headers,
    )
    assert completed.status_code == 200

    notifications = client.get(
        f"/api/v1/organizations/{organization_id}/notifications",
        headers=headers,
    )
    assert notifications.status_code == 200
    assert not any(
        item["notification_type"] in {"system_events", "campaign_completed"}
        for item in notifications.json()
    )
