"""Add eligibility suppression and atomic claim fields to campaign recipients.

Revision ID: b6e2d9a14c37
Revises: a7c3e9b5d142
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b6e2d9a14c37"
down_revision: Union[str, Sequence[str], None] = "a7c3e9b5d142"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("campaign_recipients") as batch_op:
        batch_op.drop_constraint("ck_campaign_recipient_status", type_="check")
        batch_op.create_check_constraint(
            "ck_campaign_recipient_status",
            "status IN ('queued', 'sending', 'accepted', 'sent', 'delivered', "
            "'failed', 'suppressed', 'responded', 'redeemed')",
        )
        batch_op.add_column(sa.Column("suppression_reason", sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False))
        batch_op.add_column(sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("claim_token", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("last_error", sa.String(length=240), nullable=True))
    op.create_index(
        "ix_campaign_recipients_claimable",
        "campaign_recipients",
        ["organization_id", "campaign_id", "status", "next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_campaign_recipients_claimable", table_name="campaign_recipients")
    with op.batch_alter_table("campaign_recipients") as batch_op:
        batch_op.drop_column("last_error")
        batch_op.drop_column("accepted_at")
        batch_op.drop_column("next_attempt_at")
        batch_op.drop_column("claim_token")
        batch_op.drop_column("claim_expires_at")
        batch_op.drop_column("claimed_at")
        batch_op.drop_column("attempt_count")
        batch_op.drop_column("suppression_reason")
        batch_op.drop_constraint("ck_campaign_recipient_status", type_="check")
        batch_op.create_check_constraint(
            "ck_campaign_recipient_status",
            "status IN ('queued', 'sent', 'delivered', 'failed', 'responded', 'redeemed')",
        )
