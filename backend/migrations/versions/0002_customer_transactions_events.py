"""Add tenant-scoped customer, transaction, activity, and prediction data."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_business_data"
down_revision: Union[str, Sequence[str], None] = "0001_identity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("external_id", sa.String(160)),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("email", sa.String(320)),
        sa.Column("phone", sa.String(40)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("registered_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_customers_status"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "email", name="uq_customers_org_email"),
        sa.UniqueConstraint("organization_id", "id", name="uq_customers_org_id"),
    )
    op.create_index("ix_customers_organization_id", "customers", ["organization_id"])
    op.create_table(
        "transactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("refunded_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("product_name", sa.String(160)),
        sa.Column("purchase_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("amount_cents > 0", name="ck_transactions_positive_amount"),
        sa.CheckConstraint("refunded_cents >= 0 AND refunded_cents <= amount_cents", name="ck_transactions_refund_range"),
        sa.CheckConstraint("status IN ('pending', 'succeeded', 'failed', 'cancelled', 'partially_refunded', 'refunded')", name="ck_transactions_status"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id", "customer_id"], ["customers.organization_id", "customers.id"], ondelete="RESTRICT", name="fk_transactions_customer_tenant"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("organization_id", "id", name="uq_transactions_org_id"),
    )
    op.create_index("ix_transactions_organization_id", "transactions", ["organization_id"])
    op.create_index("ix_transactions_customer_id", "transactions", ["customer_id"])
    op.create_index("ix_transactions_purchase_at", "transactions", ["purchase_at"])
    op.create_index("ix_transactions_org_purchase_at", "transactions", ["organization_id", "purchase_at"])
    op.create_table(
        "activity_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_metadata", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id", "customer_id"], ["customers.organization_id", "customers.id"], ondelete="CASCADE", name="fk_events_customer_tenant"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_activity_events_organization_id", "activity_events", ["organization_id"])
    op.create_index("ix_activity_events_customer_id", "activity_events", ["customer_id"])
    op.create_index("ix_activity_events_occurred_at", "activity_events", ["occurred_at"])
    op.create_index("ix_events_org_customer_at", "activity_events", ["organization_id", "customer_id", "occurred_at"])
    op.create_index("ix_events_org_type_at", "activity_events", ["organization_id", "event_type", "occurred_at"])
    op.create_table(
        "predictions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("probability", sa.Numeric(6, 5), nullable=False),
        sa.Column("risk_band", sa.String(8), nullable=False),
        sa.Column("model_version", sa.String(80), nullable=False),
        sa.Column("explanation", sa.JSON(), nullable=False),
        sa.Column("predicted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("probability >= 0 AND probability <= 1", name="ck_prediction_probability"),
        sa.CheckConstraint("risk_band IN ('low', 'medium', 'high')", name="ck_prediction_risk_band"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id", "customer_id"], ["customers.organization_id", "customers.id"], ondelete="CASCADE", name="fk_predictions_customer_tenant"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_predictions_organization_id", "predictions", ["organization_id"])
    op.create_index("ix_predictions_customer_id", "predictions", ["customer_id"])
    op.create_index("ix_predictions_org_customer_date", "predictions", ["organization_id", "customer_id", "predicted_at"])


def downgrade() -> None:
    for index, table in [
        ("ix_predictions_org_customer_date", "predictions"), ("ix_predictions_customer_id", "predictions"), ("ix_predictions_organization_id", "predictions"),
        ("ix_events_org_type_at", "activity_events"), ("ix_events_org_customer_at", "activity_events"), ("ix_activity_events_occurred_at", "activity_events"), ("ix_activity_events_customer_id", "activity_events"), ("ix_activity_events_organization_id", "activity_events"),
        ("ix_transactions_org_purchase_at", "transactions"), ("ix_transactions_purchase_at", "transactions"), ("ix_transactions_customer_id", "transactions"), ("ix_transactions_organization_id", "transactions"),
        ("ix_customers_organization_id", "customers"),
    ]:
        op.drop_index(index, table_name=table)
    op.drop_table("predictions")
    op.drop_table("activity_events")
    op.drop_table("transactions")
    op.drop_table("customers")
