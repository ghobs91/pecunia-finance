"""rename bridge_config_encrypted to realty_config_encrypted

Revision ID: e5a7c1d9b4f2
Revises: d4b8e1c6a902
Create Date: 2026-11-25
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

revision = "e5a7c1d9b4f2"
down_revision = "d4b8e1c6a902"
branch_labels = None
depends_on = None


def _columns(table: str) -> set[str]:
    inspector = inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns(table)}


def upgrade() -> None:
    columns = _columns("household")
    if "bridge_config_encrypted" in columns and "realty_config_encrypted" not in columns:
        with op.batch_alter_table("household") as batch:
            batch.alter_column(
                "bridge_config_encrypted", new_column_name="realty_config_encrypted"
            )


def downgrade() -> None:
    columns = _columns("household")
    if "realty_config_encrypted" in columns and "bridge_config_encrypted" not in columns:
        with op.batch_alter_table("household") as batch:
            batch.alter_column(
                "realty_config_encrypted", new_column_name="bridge_config_encrypted"
            )
