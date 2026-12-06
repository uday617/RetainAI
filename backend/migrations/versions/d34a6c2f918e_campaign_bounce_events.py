"""Add idempotent campaign bounce records and email fingerprints.

Revision ID: d34a6c2f918e
Revises: c4d8f1a2e609
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d34a6c2f918e"
down_revision: Union[str, Sequence[str], None] = "c4d8f1a2e609"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "campaign_delivery_attempts",
        sa.Column("recipient_email_fingerprint", sa.String(length=64), nullable=True),
    )
    with op.batch_alter_table("campaign_recipients") as batch_op:
        batch_op.drop_constraint("ck_campaign_recipient_status", type_="check")
        batch_op.create_check_constraint(
            "ck_campaign_recipient_status",
            "status IN ('queued', 'sending', 'accepted', 'sent', 'delivered', 'bounced', "
            "'failed', 'suppressed', 'responded', 'redeemed')",
        )
    op.create_table(
        "campaign_bounce_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("campaign_recipient_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("provider_name", sa.String(length=40), nullable=False),
        sa.Column("provider_event_id", sa.String(length=180), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("disposition", sa.String(length=24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('soft_bounce', 'hard_bounce', 'invalid_email')",
            name="ck_campaign_bounce_event_type",
        ),
        sa.CheckConstraint(
            "disposition IN ('applied', 'stale_attempt')",
            name="ck_campaign_bounce_event_disposition",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "campaign_recipient_id"],
            ["campaign_recipients.organization_id", "campaign_recipients.id"],
            name="fk_campaign_bounce_events_recipient_tenant",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "provider_name", "provider_event_id",
            name="uq_campaign_bounce_event_provider_id",
        ),
    )
    op.create_index(
        "ix_campaign_bounce_events_recipient_time",
        "campaign_bounce_events",
        ["organization_id", "campaign_recipient_id", "occurred_at"],
    )
    op.create_index(
        "ix_campaign_bounce_events_organization_id",
        "campaign_bounce_events",
        ["organization_id"],
    )
    op.create_index(
        "ix_campaign_bounce_events_campaign_recipient_id",
        "campaign_bounce_events",
        ["campaign_recipient_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_campaign_bounce_events_campaign_recipient_id", table_name="campaign_bounce_events")
    op.drop_index("ix_campaign_bounce_events_organization_id", table_name="campaign_bounce_events")
    op.drop_index("ix_campaign_bounce_events_recipient_time", table_name="campaign_bounce_events")
    op.drop_table("campaign_bounce_events")
    with op.batch_alter_table("campaign_recipients") as batch_op:
        batch_op.drop_constraint("ck_campaign_recipient_status", type_="check")
        batch_op.create_check_constraint(
            "ck_campaign_recipient_status",
            "status IN ('queued', 'sending', 'accepted', 'sent', 'delivered', "
            "'failed', 'suppressed', 'responded', 'redeemed')",
        )
    op.drop_column("campaign_delivery_attempts", "recipient_email_fingerprint")
