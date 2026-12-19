"""add fund_label

The household's own ticker/name for each advisor sleeve. A label annotates
data the household already owns; it is never a recommendation.

Revision ID: a3c1f7e2b9d5
Revises: f6b9c3d8a1e4
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3c1f7e2b9d5"
down_revision: str | None = "f6b9c3d8a1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "fund_label",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("household_id", sa.Uuid(), nullable=False),
        sa.Column("asset_class", sa.String(length=30), nullable=False),
        sa.Column("label", sa.String(length=40), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["household_id"], ["household.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("household_id", "asset_class", name="uq_fund_label_sleeve"),
    )
    op.create_index("ix_fund_label_household_id", "fund_label", ["household_id"])


def downgrade() -> None:
    op.drop_index("ix_fund_label_household_id", table_name="fund_label")
    op.drop_table("fund_label")
