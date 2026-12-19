"""add household_profile table

Revision ID: f6b9c3d8a1e4
Revises: e5a7c1d9b4f2
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6b9c3d8a1e4"
down_revision: str | None = "e5a7c1d9b4f2"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "household_profile",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "household_id",
            sa.Uuid(),
            sa.ForeignKey("household.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("birth_year", sa.Integer(), nullable=True),
        sa.Column("partner_birth_year", sa.Integer(), nullable=True),
        sa.Column("retirement_age", sa.Integer(), nullable=False, server_default="65"),
        sa.Column("risk_tolerance", sa.String(length=20), nullable=False, server_default="moderate"),
        sa.Column("dependents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("annual_income_override", sa.Numeric(14, 2), nullable=True),
        sa.Column("essential_monthly_override", sa.Numeric(12, 2), nullable=True),
        sa.Column("checking_buffer_months", sa.Numeric(4, 1), nullable=False, server_default="1.0"),
        sa.Column("target_emergency_months", sa.Numeric(4, 1), nullable=False, server_default="6.0"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_household_profile_household_id", "household_profile", ["household_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_household_profile_household_id", table_name="household_profile")
    op.drop_table("household_profile")
