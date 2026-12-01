"""link a financial goal to the account that holds its money

Revision ID: a1f4c7d2e903
Revises: 5c1e7a9b2d40
Create Date: 2026-11-24
"""

from alembic import op
import sqlalchemy as sa

revision = "a1f4c7d2e903"
down_revision = "5c1e7a9b2d40"
branch_labels = None
depends_on = None


def _columns(inspector, table):
    return {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if "account_id" in _columns(inspector, "financial_goal"):
        return
    with op.batch_alter_table("financial_goal") as batch:
        batch.add_column(sa.Column("account_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_financial_goal_account_id", "financial_account", ["account_id"], ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_financial_goal_account_id", ["account_id"])


def downgrade() -> None:
    with op.batch_alter_table("financial_goal") as batch:
        batch.drop_index("ix_financial_goal_account_id")
        batch.drop_constraint("fk_financial_goal_account_id", type_="foreignkey")
        batch.drop_column("account_id")
