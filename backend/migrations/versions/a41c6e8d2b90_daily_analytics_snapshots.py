"""daily organization churn and retention snapshots

Revision ID: a41c6e8d2b90
Revises: d9d7247ce13a
Create Date: 2026-12-05
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a41c6e8d2b90"
down_revision: Union[str, Sequence[str], None] = "d9d7247ce13a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analytics_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("inactivity_days", sa.Integer(), nullable=False),
        sa.Column("eligible_customers", sa.Integer(), nullable=False),
        sa.Column("churned_customers", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("inactivity_days BETWEEN 30 AND 365", name="ck_analytics_snapshot_window"),
        sa.CheckConstraint(
            "eligible_customers >= 0 AND churned_customers >= 0 AND churned_customers <= eligible_customers",
            name="ck_analytics_snapshot_counts",
        ),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "organization_id",
            "snapshot_date",
            "inactivity_days",
            name="uq_analytics_snapshot_org_date_window",
        ),
    )
    op.create_index(
        op.f("ix_analytics_snapshots_organization_id"),
        "analytics_snapshots",
        ["organization_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_analytics_snapshots_organization_id"), table_name="analytics_snapshots")
    op.drop_table("analytics_snapshots")
