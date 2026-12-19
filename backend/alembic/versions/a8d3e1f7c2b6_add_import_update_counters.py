"""add import update counters

A re-sent charge used to be counted as a duplicate and otherwise ignored, so a
row that the connector wrote as pending never became posted. The batch now
records how many rows were corrected and how many of the duplicates were only
a heuristic match.

Revision ID: a8d3e1f7c2b6
Revises: d7f2a05c9b31
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a8d3e1f7c2b6"
down_revision: str | None = "d7f2a05c9b31"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "import_batch",
        sa.Column("rows_probable", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "import_batch",
        sa.Column("rows_updated", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("import_batch", "rows_updated")
    op.drop_column("import_batch", "rows_probable")
