"""Add tenant-scoped campaign delivery attempt history.

Revision ID: c4d8f1a2e609
Revises: b6e2d9a14c37
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4d8f1a2e609"
down_revision: Union[str, Sequence[str], None] = "b6e2d9a14c37"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("campaign_recipients") as batch_op:
        batch_op.create_unique_constraint("uq_campaign_recipients_org_id", ["organization_id", "id"])
    op.create_table(
        "campaign_delivery_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("campaign_recipient_id", sa.Uuid(), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("smtp_accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "outcome IN ('sending', 'accepted', 'retryable_failure', 'terminal_failure', "
            "'outcome_unknown', 'suppressed')",
            name="ck_campaign_delivery_attempt_outcome",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "campaign_recipient_id"],
            ["campaign_recipients.organization_id", "campaign_recipients.id"],
            name="fk_campaign_delivery_attempts_recipient_tenant",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "campaign_recipient_id",
            "attempt_number",
            name="uq_campaign_delivery_attempt_recipient_number",
        ),
    )
    op.create_index(
        "ix_campaign_delivery_attempts_org_recipient",
        "campaign_delivery_attempts",
        ["organization_id", "campaign_recipient_id", "started_at"],
    )
    op.create_index(
        "ix_campaign_delivery_attempts_organization_id",
        "campaign_delivery_attempts",
        ["organization_id"],
    )
    op.create_index(
        "ix_campaign_delivery_attempts_campaign_recipient_id",
        "campaign_delivery_attempts",
        ["campaign_recipient_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_campaign_delivery_attempts_campaign_recipient_id",
        table_name="campaign_delivery_attempts",
    )
    op.drop_index(
        "ix_campaign_delivery_attempts_organization_id",
        table_name="campaign_delivery_attempts",
    )
    op.drop_index(
        "ix_campaign_delivery_attempts_org_recipient",
        table_name="campaign_delivery_attempts",
    )
    op.drop_table("campaign_delivery_attempts")
    with op.batch_alter_table("campaign_recipients") as batch_op:
        batch_op.drop_constraint("uq_campaign_recipients_org_id", type_="unique")
