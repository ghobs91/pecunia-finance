"""add tax break dismissal

Revision ID: b7e4c9d1a2f3
Revises: a8d3e1f7c2b6
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b7e4c9d1a2f3"
down_revision: str | None = "a8d3e1f7c2b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tax_break_dismissal",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("household_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("slug", sa.String(length=160), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["household_id"], ["household.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("household_id", "slug", name="uq_tax_break_dismissal_household_slug"),
    )
    op.create_index(
        "ix_tax_break_dismissal_household_id",
        "tax_break_dismissal",
        ["household_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_tax_break_dismissal_household_id", table_name="tax_break_dismissal")
    op.drop_table("tax_break_dismissal")
