"""Persist randomized campaign experiments and customer assignments.

Revision ID: e2f6a91c4b73
Revises: d34a6c2f918e, d9d7247ce13a
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e2f6a91c4b73"
down_revision: Union[str, Sequence[str], None] = ("d34a6c2f918e", "d9d7247ce13a")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("campaigns") as batch_op:
        batch_op.create_unique_constraint("uq_campaigns_org_id", ["organization_id", "id"])
    op.create_table(
        "campaign_experiments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("control_percentage", sa.Integer(), nullable=False),
        sa.Column("outcome_window_days", sa.Integer(), nullable=False),
        sa.Column("randomization_seed", sa.String(length=64), nullable=False),
        sa.Column("transaction_data_complete_through", sa.DateTime(timezone=True), nullable=True),
        sa.Column("transaction_data_source", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "control_percentage BETWEEN 1 AND 50",
            name="ck_campaign_experiment_control_percentage",
        ),
        sa.CheckConstraint(
            "outcome_window_days BETWEEN 1 AND 365",
            name="ck_campaign_experiment_outcome_window",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "campaign_id"],
            ["campaigns.organization_id", "campaigns.id"],
            name="fk_campaign_experiments_campaign_tenant",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("campaign_id", name="uq_campaign_experiments_campaign"),
        sa.UniqueConstraint(
            "organization_id", "campaign_id",
            name="uq_campaign_experiments_org_campaign",
        ),
    )
    op.create_index(
        "ix_campaign_experiments_organization_id",
        "campaign_experiments",
        ["organization_id"],
    )
    op.create_index(
        "ix_campaign_experiments_campaign_id",
        "campaign_experiments",
        ["campaign_id"],
    )
    op.create_table(
        "campaign_experiment_assignments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("campaign_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("variant", sa.String(length=12), nullable=False),
        sa.Column("assignment_bucket", sa.Integer(), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "variant IN ('treatment', 'control')",
            name="ck_campaign_experiment_assignment_variant",
        ),
        sa.CheckConstraint(
            "assignment_bucket BETWEEN 0 AND 9999",
            name="ck_campaign_experiment_assignment_bucket",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "campaign_id"],
            ["campaign_experiments.organization_id", "campaign_experiments.campaign_id"],
            name="fk_campaign_experiment_assignments_experiment_tenant",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "customer_id"],
            ["customers.organization_id", "customers.id"],
            name="fk_campaign_experiment_assignments_customer_tenant",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id", "campaign_id", "customer_id",
            name="uq_campaign_experiment_assignment_customer",
        ),
    )
    op.create_index(
        "ix_campaign_experiment_assignments_organization_id",
        "campaign_experiment_assignments",
        ["organization_id"],
    )
    op.create_index(
        "ix_campaign_experiment_assignments_campaign_id",
        "campaign_experiment_assignments",
        ["campaign_id"],
    )
    op.create_index(
        "ix_campaign_experiment_assignments_customer_id",
        "campaign_experiment_assignments",
        ["customer_id"],
    )
    op.create_index(
        "ix_campaign_experiment_assignments_variant",
        "campaign_experiment_assignments",
        ["organization_id", "campaign_id", "variant"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_campaign_experiment_assignments_variant",
        table_name="campaign_experiment_assignments",
    )
    op.drop_index(
        "ix_campaign_experiment_assignments_customer_id",
        table_name="campaign_experiment_assignments",
    )
    op.drop_index(
        "ix_campaign_experiment_assignments_campaign_id",
        table_name="campaign_experiment_assignments",
    )
    op.drop_index(
        "ix_campaign_experiment_assignments_organization_id",
        table_name="campaign_experiment_assignments",
    )
    op.drop_table("campaign_experiment_assignments")
    op.drop_index(
        "ix_campaign_experiments_campaign_id",
        table_name="campaign_experiments",
    )
    op.drop_index(
        "ix_campaign_experiments_organization_id",
        table_name="campaign_experiments",
    )
    op.drop_table("campaign_experiments")
    with op.batch_alter_table("campaigns") as batch_op:
        batch_op.drop_constraint("uq_campaigns_org_id", type_="unique")
