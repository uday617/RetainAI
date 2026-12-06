"""Add tenant-scoped customer marketing consent and email action tokens.

Revision ID: a7c3e9b5d142
Revises: f12bd3a4c890
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a7c3e9b5d142"
down_revision: Union[str, Sequence[str], None] = "f12bd3a4c890"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "customer_channel_subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=24), server_default="email", nullable=False),
        sa.Column("purpose", sa.String(length=32), server_default="marketing", nullable=False),
        sa.Column("consent_status", sa.String(length=20), server_default="unknown", nullable=False),
        sa.Column("consented_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consent_source", sa.String(length=40), nullable=True),
        sa.Column("policy_version", sa.String(length=80), nullable=True),
        sa.Column("unsubscribed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivery_status", sa.String(length=20), server_default="unknown", nullable=False),
        sa.Column("last_bounced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("soft_bounce_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "consent_status IN ('unknown', 'pending', 'subscribed', 'unsubscribed')",
            name="ck_customer_channel_subscription_consent_status",
        ),
        sa.CheckConstraint(
            "delivery_status IN ('unknown', 'invalid', 'soft_bounced', 'hard_bounced')",
            name="ck_customer_channel_subscription_delivery_status",
        ),
        sa.CheckConstraint(
            "consent_status != 'subscribed' OR "
            "(consented_at IS NOT NULL AND consent_source IS NOT NULL AND policy_version IS NOT NULL)",
            name="ck_customer_channel_subscription_confirmed_evidence",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_customer_channel_subscriptions_customer_tenant",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "customer_id", "channel", "purpose",
            name="uq_customer_channel_subscription_scope",
        ),
    )
    op.create_index(
        "ix_customer_channel_subscription_eligibility",
        "customer_channel_subscriptions",
        ["organization_id", "channel", "purpose", "consent_status", "delivery_status"],
    )
    op.create_index(
        "ix_customer_channel_subscriptions_organization_id",
        "customer_channel_subscriptions",
        ["organization_id"],
    )
    op.create_index(
        "ix_customer_channel_subscriptions_customer_id",
        "customer_channel_subscriptions",
        ["customer_id"],
    )

    op.create_table(
        "customer_consent_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(length=24), server_default="email", nullable=False),
        sa.Column("purpose", sa.String(length=32), server_default="marketing", nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("policy_version", sa.String(length=80), nullable=True),
        sa.Column("evidence_reference", sa.String(length=240), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("event_metadata", sa.JSON(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('opt_in_requested', 'opt_in_confirmed', 'consent_recorded', "
            "'consent_withdrawn', 'email_changed', 'soft_bounce', 'hard_bounce', 'invalid_email')",
            name="ck_customer_consent_event_type",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_customer_consent_events_customer_tenant",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_customer_consent_events_customer_time",
        "customer_consent_events",
        ["organization_id", "customer_id", "recorded_at"],
    )
    op.create_index(
        "ix_customer_consent_events_organization_id",
        "customer_consent_events",
        ["organization_id"],
    )
    op.create_index(
        "ix_customer_consent_events_customer_id",
        "customer_consent_events",
        ["customer_id"],
    )

    op.create_table(
        "customer_email_action_tokens",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "action IN ('opt_in_confirmation', 'unsubscribe')",
            name="ck_customer_email_action_token_action",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_customer_email_action_tokens_customer_tenant",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_customer_email_action_token_hash"),
    )
    op.create_index(
        "ix_customer_email_action_tokens_scope",
        "customer_email_action_tokens",
        ["organization_id", "customer_id", "action", "revoked_at"],
    )
    op.create_index(
        "ix_customer_email_action_tokens_organization_id",
        "customer_email_action_tokens",
        ["organization_id"],
    )
    op.create_index(
        "ix_customer_email_action_tokens_customer_id",
        "customer_email_action_tokens",
        ["customer_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_customer_email_action_tokens_customer_id", table_name="customer_email_action_tokens")
    op.drop_index("ix_customer_email_action_tokens_organization_id", table_name="customer_email_action_tokens")
    op.drop_index("ix_customer_email_action_tokens_scope", table_name="customer_email_action_tokens")
    op.drop_table("customer_email_action_tokens")

    op.drop_index("ix_customer_consent_events_customer_id", table_name="customer_consent_events")
    op.drop_index("ix_customer_consent_events_organization_id", table_name="customer_consent_events")
    op.drop_index("ix_customer_consent_events_customer_time", table_name="customer_consent_events")
    op.drop_table("customer_consent_events")

    op.drop_index("ix_customer_channel_subscriptions_customer_id", table_name="customer_channel_subscriptions")
    op.drop_index("ix_customer_channel_subscriptions_organization_id", table_name="customer_channel_subscriptions")
    op.drop_index("ix_customer_channel_subscription_eligibility", table_name="customer_channel_subscriptions")
    op.drop_table("customer_channel_subscriptions")
