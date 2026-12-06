"""remove duplicate password reset token uniqueness

Revision ID: f12bd3a4c890
Revises: a41c6e8d2b90
Create Date: 2026-12-05
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f12bd3a4c890"
down_revision: Union[str, Sequence[str], None] = "a41c6e8d2b90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.drop_constraint("password_resets_token_hash_key", "password_resets", type_="unique")
    elif dialect == "sqlite":
        with op.batch_alter_table(
            "password_resets",
            naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
        ) as batch_op:
            batch_op.drop_constraint("uq_password_resets_token_hash", type_="unique")
    else:
        raise RuntimeError(f"Password reset constraint migration does not support dialect {dialect!r}")


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.create_unique_constraint("password_resets_token_hash_key", "password_resets", ["token_hash"])
    elif dialect == "sqlite":
        with op.batch_alter_table(
            "password_resets",
            naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
        ) as batch_op:
            batch_op.create_unique_constraint("uq_password_resets_token_hash", ["token_hash"])
    else:
        raise RuntimeError(f"Password reset constraint migration does not support dialect {dialect!r}")
