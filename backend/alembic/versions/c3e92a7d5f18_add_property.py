"""add property and property_valuation, household bridge credentials

Revision ID: c3e92a7d5f18
Revises: b2d81f4a6c07
Create Date: 2026-11-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3e92a7d5f18"
down_revision: str | None = "b2d81f4a6c07"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    if "bridge_config_encrypted" not in _columns("household"):
        with op.batch_alter_table("household") as batch:
            batch.add_column(sa.Column("bridge_config_encrypted", sa.Text(), nullable=True))

    if "property" not in _tables():
        op.create_table(
            "property",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column(
                "household_id",
                sa.Uuid(),
                sa.ForeignKey("household.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=120), nullable=False, server_default="Home"),
            sa.Column("address_line1", sa.String(length=200), nullable=False),
            sa.Column("address_line2", sa.String(length=200), nullable=True),
            sa.Column("city", sa.String(length=120), nullable=False),
            sa.Column("state", sa.String(length=32), nullable=False),
            sa.Column("postal_code", sa.String(length=16), nullable=False),
            sa.Column("country", sa.String(length=2), nullable=False, server_default="US"),
            sa.Column("apn", sa.String(length=64), nullable=True),
            sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=True),
            sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=True),
            sa.Column("market_value", sa.Numeric(precision=18, scale=2), nullable=True),
            sa.Column("market_value_source", sa.String(length=32), nullable=True),
            sa.Column("market_value_as_of", sa.Date(), nullable=True),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_sync_error", sa.Text(), nullable=True),
            sa.Column(
                "mortgage_account_id",
                sa.Uuid(),
                sa.ForeignKey("financial_account.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_property_household_id", "property", ["household_id"])
        op.create_index("ix_property_mortgage_account_id", "property", ["mortgage_account_id"])
        op.create_index("ix_property_household_created", "property", ["household_id", "created_at"])

    if "property_valuation" not in _tables():
        op.create_table(
            "property_valuation",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column(
                "property_id",
                sa.Uuid(),
                sa.ForeignKey("property.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("as_of_date", sa.Date(), nullable=False),
            sa.Column("market_value", sa.Numeric(precision=18, scale=2), nullable=False),
            sa.Column("source", sa.String(length=32), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint(
                "property_id", "as_of_date", name="uq_property_valuation_date"
            ),
        )
        op.create_index(
            "ix_property_valuation_property_id", "property_valuation", ["property_id"]
        )
        op.create_index(
            "ix_property_valuation_property_date",
            "property_valuation",
            ["property_id", "as_of_date"],
        )


def downgrade() -> None:
    if "property_valuation" in _tables():
        op.drop_table("property_valuation")
    if "property" in _tables():
        op.drop_table("property")
    if "bridge_config_encrypted" in _columns("household"):
        with op.batch_alter_table("household") as batch:
            batch.drop_column("bridge_config_encrypted")
