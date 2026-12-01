"""add budget table

Revision ID: 5c1e7a9b2d40
Revises: 0d4f63fe89de
Create Date: 2026-11-23 20:15:00

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "5c1e7a9b2d40"
down_revision: Union[str, None] = "0d4f63fe89de"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "budget",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("period", sa.String(length=20), nullable=False, server_default="monthly"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["category_id"], ["category.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["household_id"], ["household.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_budget_household_id", "budget", ["household_id"])
    op.create_index("ix_budget_category_id", "budget", ["category_id"])


def downgrade() -> None:
    op.drop_index("ix_budget_category_id", table_name="budget")
    op.drop_index("ix_budget_household_id", table_name="budget")
    op.drop_table("budget")
