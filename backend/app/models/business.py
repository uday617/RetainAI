import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_customers_org_id"),
        UniqueConstraint("organization_id", "email", name="uq_customers_org_email"),
        CheckConstraint("status IN ('active', 'archived')", name="ck_customers_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CustomerChannelSubscription(Base):
    __tablename__ = "customer_channel_subscriptions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_customer_channel_subscriptions_customer_tenant",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "organization_id", "customer_id", "channel", "purpose",
            name="uq_customer_channel_subscription_scope",
        ),
        CheckConstraint(
            "consent_status IN ('unknown', 'pending', 'subscribed', 'unsubscribed')",
            name="ck_customer_channel_subscription_consent_status",
        ),
        CheckConstraint(
            "delivery_status IN ('unknown', 'invalid', 'soft_bounced', 'hard_bounced')",
            name="ck_customer_channel_subscription_delivery_status",
        ),
        CheckConstraint(
            "consent_status != 'subscribed' OR "
            "(consented_at IS NOT NULL AND consent_source IS NOT NULL AND policy_version IS NOT NULL)",
            name="ck_customer_channel_subscription_confirmed_evidence",
        ),
        Index(
            "ix_customer_channel_subscription_eligibility",
            "organization_id", "channel", "purpose", "consent_status", "delivery_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    channel: Mapped[str] = mapped_column(String(24), default="email", server_default="email")
    purpose: Mapped[str] = mapped_column(String(32), default="marketing", server_default="marketing")
    consent_status: Mapped[str] = mapped_column(String(20), default="unknown", server_default="unknown")
    consented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    policy_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    unsubscribed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivery_status: Mapped[str] = mapped_column(String(20), default="unknown", server_default="unknown")
    last_bounced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    soft_bounce_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CustomerConsentEvent(Base):
    __tablename__ = "customer_consent_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_customer_consent_events_customer_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "event_type IN ('opt_in_requested', 'opt_in_confirmed', 'consent_recorded', "
            "'consent_withdrawn', 'email_changed', 'soft_bounce', 'hard_bounce', 'invalid_email')",
            name="ck_customer_consent_event_type",
        ),
        Index("ix_customer_consent_events_customer_time", "organization_id", "customer_id", "recorded_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    channel: Mapped[str] = mapped_column(String(24), default="email", server_default="email")
    purpose: Mapped[str] = mapped_column(String(32), default="marketing", server_default="marketing")
    event_type: Mapped[str] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(40))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    policy_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    evidence_reference: Mapped[str | None] = mapped_column(String(240), nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    metadata_json: Mapped[dict] = mapped_column("event_metadata", JSON, default=dict)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomerEmailActionToken(Base):
    __tablename__ = "customer_email_action_tokens"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_customer_email_action_tokens_customer_tenant",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "action IN ('opt_in_confirmation', 'unsubscribe')",
            name="ck_customer_email_action_token_action",
        ),
        UniqueConstraint("token_hash", name="uq_customer_email_action_token_hash"),
        Index(
            "ix_customer_email_action_tokens_scope",
            "organization_id", "customer_id", "action", "revoked_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    action: Mapped[str] = mapped_column(String(32))
    token_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_transactions_org_id"),
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_transactions_customer_tenant",
        ),
        CheckConstraint("amount_cents > 0", name="ck_transactions_positive_amount"),
        CheckConstraint("refunded_cents >= 0 AND refunded_cents <= amount_cents", name="ck_transactions_refund_range"),
        CheckConstraint("status IN ('pending', 'succeeded', 'failed', 'cancelled', 'partially_refunded', 'refunded')", name="ck_transactions_status"),
        Index("ix_transactions_org_purchase_at", "organization_id", "purchase_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    refunded_cents: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(24), default="succeeded", nullable=False)
    product_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    purchase_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ActivityEvent(Base):
    __tablename__ = "activity_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            ondelete="CASCADE",
            name="fk_events_customer_tenant",
        ),
        Index("ix_events_org_customer_at", "organization_id", "customer_id", "occurred_at"),
        Index("ix_events_org_type_at", "organization_id", "event_type", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    event_type: Mapped[str] = mapped_column(String(40))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    metadata_json: Mapped[dict] = mapped_column("event_metadata", JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Prediction(Base):
    __tablename__ = "predictions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            ondelete="CASCADE",
            name="fk_predictions_customer_tenant",
        ),
        CheckConstraint("probability >= 0 AND probability <= 1", name="ck_prediction_probability"),
        CheckConstraint("risk_band IN ('low', 'medium', 'high')", name="ck_prediction_risk_band"),
        Index("ix_predictions_org_customer_date", "organization_id", "customer_id", "predicted_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    probability: Mapped[float] = mapped_column(Numeric(6, 5))
    risk_band: Mapped[str] = mapped_column(String(8))
    model_version: Mapped[str] = mapped_column(String(80))
    explanation: Mapped[dict] = mapped_column(JSON, default=dict)
    predicted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AnalyticsSnapshot(Base):
    __tablename__ = "analytics_snapshots"
    __table_args__ = (
        UniqueConstraint("organization_id", "snapshot_date", "inactivity_days", name="uq_analytics_snapshot_org_date_window"),
        CheckConstraint("inactivity_days BETWEEN 30 AND 365", name="ck_analytics_snapshot_window"),
        CheckConstraint("eligible_customers >= 0 AND churned_customers >= 0 AND churned_customers <= eligible_customers", name="ck_analytics_snapshot_counts"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    inactivity_days: Mapped[int] = mapped_column(Integer, nullable=False)
    eligible_customers: Mapped[int] = mapped_column(Integer, nullable=False)
    churned_customers: Mapped[int] = mapped_column(Integer, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (UniqueConstraint("organization_id", "version", name="uq_model_version_org_version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True, index=True)
    version: Mapped[str] = mapped_column(String(80))
    algorithm: Mapped[str] = mapped_column(String(80))
    target_definition: Mapped[str] = mapped_column(String(500))
    features: Mapped[list] = mapped_column(JSON)
    metrics: Mapped[dict] = mapped_column(JSON)
    is_calibrated: Mapped[bool] = mapped_column(default=False, nullable=False)
    artifact_path: Mapped[str] = mapped_column(String(500))
    trained_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Segment(Base):
    __tablename__ = "segments"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_segments_org_name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rule: Mapped[dict] = mapped_column(JSON)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SegmentMembership(Base):
    __tablename__ = "segment_memberships"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "customer_id"], ["customers.organization_id", "customers.id"], ondelete="CASCADE", name="fk_segment_members_customer_tenant"),
        UniqueConstraint("segment_id", "customer_id", "entered_at", name="uq_segment_membership_interval"),
        Index("ix_segment_memberships_active", "organization_id", "segment_id", "exited_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    segment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("segments.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    exited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'scheduled', 'running', 'paused', 'completed', 'cancelled')", name="ck_campaign_status"),
        UniqueConstraint("organization_id", "id", name="uq_campaigns_org_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    segment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("segments.id", ondelete="SET NULL"), nullable=True)
    name: Mapped[str] = mapped_column(String(160))
    objective: Mapped[str] = mapped_column(String(500))
    channel: Mapped[str] = mapped_column(String(24), default="manual")
    status: Mapped[str] = mapped_column(String(24), default="draft")
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CampaignExperiment(Base):
    __tablename__ = "campaign_experiments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "campaign_id"],
            ["campaigns.organization_id", "campaigns.id"],
            name="fk_campaign_experiments_campaign_tenant",
            ondelete="CASCADE",
        ),
        UniqueConstraint("campaign_id", name="uq_campaign_experiments_campaign"),
        UniqueConstraint("organization_id", "campaign_id", name="uq_campaign_experiments_org_campaign"),
        CheckConstraint("control_percentage BETWEEN 1 AND 50", name="ck_campaign_experiment_control_percentage"),
        CheckConstraint("outcome_window_days BETWEEN 1 AND 365", name="ck_campaign_experiment_outcome_window"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(index=True)
    control_percentage: Mapped[int] = mapped_column(Integer)
    outcome_window_days: Mapped[int] = mapped_column(Integer)
    randomization_seed: Mapped[str] = mapped_column(String(64))
    transaction_data_complete_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    transaction_data_source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CampaignExperimentAssignment(Base):
    __tablename__ = "campaign_experiment_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "campaign_id"],
            ["campaign_experiments.organization_id", "campaign_experiments.campaign_id"],
            name="fk_campaign_experiment_assignments_experiment_tenant",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_campaign_experiment_assignments_customer_tenant",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "organization_id", "campaign_id", "customer_id",
            name="uq_campaign_experiment_assignment_customer",
        ),
        CheckConstraint("variant IN ('treatment', 'control')", name="ck_campaign_experiment_assignment_variant"),
        CheckConstraint("assignment_bucket BETWEEN 0 AND 9999", name="ck_campaign_experiment_assignment_bucket"),
        Index("ix_campaign_experiment_assignments_variant", "organization_id", "campaign_id", "variant"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    variant: Mapped[str] = mapped_column(String(12))
    assignment_bucket: Mapped[int] = mapped_column(Integer)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CampaignRecipient(Base):
    __tablename__ = "campaign_recipients"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "customer_id"], ["customers.organization_id", "customers.id"], ondelete="CASCADE", name="fk_campaign_recipient_customer_tenant"),
        UniqueConstraint("campaign_id", "customer_id", name="uq_campaign_recipient_customer"),
        UniqueConstraint("organization_id", "id", name="uq_campaign_recipients_org_id"),
        CheckConstraint("status IN ('queued', 'sending', 'accepted', 'sent', 'delivered', 'bounced', 'failed', 'suppressed', 'responded', 'redeemed')", name="ck_campaign_recipient_status"),
        Index("ix_campaign_recipients_claimable", "organization_id", "campaign_id", "status", "next_attempt_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    suppression_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(240), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), unique=True, nullable=True)


class CampaignDeliveryAttempt(Base):
    __tablename__ = "campaign_delivery_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "campaign_recipient_id"],
            ["campaign_recipients.organization_id", "campaign_recipients.id"],
            name="fk_campaign_delivery_attempts_recipient_tenant",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "campaign_recipient_id",
            "attempt_number",
            name="uq_campaign_delivery_attempt_recipient_number",
        ),
        CheckConstraint(
            "outcome IN ('sending', 'accepted', 'retryable_failure', 'terminal_failure', "
            "'outcome_unknown', 'suppressed')",
            name="ck_campaign_delivery_attempt_outcome",
        ),
        Index(
            "ix_campaign_delivery_attempts_org_recipient",
            "organization_id",
            "campaign_recipient_id",
            "started_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    campaign_recipient_id: Mapped[uuid.UUID] = mapped_column(index=True)
    attempt_number: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(24))
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    recipient_email_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    smtp_accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CampaignBounceEvent(Base):
    __tablename__ = "campaign_bounce_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "campaign_recipient_id"],
            ["campaign_recipients.organization_id", "campaign_recipients.id"],
            name="fk_campaign_bounce_events_recipient_tenant",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "event_type IN ('soft_bounce', 'hard_bounce', 'invalid_email')",
            name="ck_campaign_bounce_event_type",
        ),
        CheckConstraint(
            "disposition IN ('applied', 'stale_attempt')",
            name="ck_campaign_bounce_event_disposition",
        ),
        UniqueConstraint(
            "organization_id", "provider_name", "provider_event_id",
            name="uq_campaign_bounce_event_provider_id",
        ),
        Index(
            "ix_campaign_bounce_events_recipient_time",
            "organization_id", "campaign_recipient_id", "occurred_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    campaign_recipient_id: Mapped[uuid.UUID] = mapped_column(index=True)
    attempt_number: Mapped[int] = mapped_column(Integer)
    provider_name: Mapped[str] = mapped_column(String(40))
    provider_event_id: Mapped[str] = mapped_column(String(180))
    event_type: Mapped[str] = mapped_column(String(24))
    disposition: Mapped[str] = mapped_column(String(24))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Offer(Base):
    __tablename__ = "offers"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_offer_org_code"),
        CheckConstraint("discount_type IN ('percent', 'fixed')", name="ck_offer_discount_type"),
        CheckConstraint("discount_value > 0", name="ck_offer_positive_discount"),
        CheckConstraint("max_redemptions IS NULL OR max_redemptions > 0", name="ck_offer_redemption_limit"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    campaign_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120), default="Retention offer")
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    discount_type: Mapped[str] = mapped_column(String(12))
    discount_value: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    max_redemptions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_per_customer: Mapped[int] = mapped_column(Integer, default=1)
    eligibility_rules: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OfferRedemption(Base):
    __tablename__ = "offer_redemptions"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "customer_id"], ["customers.organization_id", "customers.id"], ondelete="RESTRICT", name="fk_offer_redemptions_customer_tenant"),
        ForeignKeyConstraint(["organization_id", "transaction_id"], ["transactions.organization_id", "transactions.id"], ondelete="RESTRICT", name="fk_offer_redemptions_transaction_tenant"),
        CheckConstraint("discount_cents > 0", name="ck_offer_redemption_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    offer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offers.id", ondelete="RESTRICT"), index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(index=True)
    transaction_id: Mapped[uuid.UUID] = mapped_column(index=True)
    discount_cents: Mapped[int] = mapped_column(Integer)
    redeemed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    notification_type: Mapped[str] = mapped_column(String(60))
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(String(500))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_notification_preference_org_user"),
        ForeignKeyConstraint(["organization_id", "user_id"], ["memberships.organization_id", "memberships.user_id"], ondelete="CASCADE", name="fk_notification_preferences_membership"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AssistantConversation(Base):
    __tablename__ = "assistant_conversations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(160), default="New conversation")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AssistantMessage(Base):
    __tablename__ = "assistant_messages"
    __table_args__ = (CheckConstraint("role IN ('user', 'assistant', 'tool')", name="ck_assistant_message_role"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assistant_conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(12))
    content: Mapped[str] = mapped_column(String(12000))
    tool_metadata: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
