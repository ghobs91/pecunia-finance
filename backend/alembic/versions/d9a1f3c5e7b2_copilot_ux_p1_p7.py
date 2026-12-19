"""copilot ux p1-p7

Revision ID: d9a1f3c5e7b2
Revises: b7e4c9d1a2f3
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d9a1f3c5e7b2"
down_revision: str | None = "b7e4c9d1a2f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "budget",
        sa.Column("rollover", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "transaction",
        sa.Column("refund_of_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_transaction_refund_of_id",
        "transaction",
        "transaction",
        ["refund_of_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_transaction_refund_of_id", "transaction", ["refund_of_id"], unique=False)

    op.add_column(
        "recurring_transaction_rule",
        sa.Column(
            "triage_status", sa.String(length=20), nullable=False, server_default="undecided"
        ),
    )
    op.add_column(
        "recurring_transaction_rule",
        sa.Column("notes", sa.Text(), nullable=True),
    )

    op.create_table(
        "triage_dismissal",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("household_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_key", sa.String(length=255), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["household_id"], ["household.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "household_id", "item_key", name="uq_triage_dismissal_household_item"
        ),
    )
    op.create_index(
        "ix_triage_dismissal_household_id",
        "triage_dismissal",
        ["household_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_triage_dismissal_household_id", table_name="triage_dismissal")
    op.drop_table("triage_dismissal")
    op.drop_column("recurring_transaction_rule", "notes")
    op.drop_column("recurring_transaction_rule", "triage_status")
    op.drop_index("ix_transaction_refund_of_id", table_name="transaction")
    op.drop_constraint("fk_transaction_refund_of_id", "transaction", type_="foreignkey")
    op.drop_column("transaction", "refund_of_id")
    op.drop_column("budget", "rollover")
