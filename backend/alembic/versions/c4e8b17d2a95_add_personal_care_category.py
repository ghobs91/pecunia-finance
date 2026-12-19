"""add Personal Care category to every existing household

Starter categories are only created at registration
(`services.categories.ensure_default_categories`) and by the demo seed, which
both skip an existing database. Without this backfill, a household that already
exists would never see the new category in Settings, so haircuts and nail
appointments would keep landing in Shopping/Healthcare.

Revision ID: c4e8b17d2a95
Revises: a3c1f7e2b9d5
Create Date: 2026-12-06 06:20:00

"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4e8b17d2a95"
down_revision: Union[str, None] = "a3c1f7e2b9d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CATEGORY_NAME = "Personal Care"
CATEGORY_COLOR = "#c026d3"


def upgrade() -> None:
    bind = op.get_bind()
    household_ids = bind.execute(sa.text("SELECT id FROM household")).scalars().all()
    have_it = {
        row
        for (row,) in bind.execute(
            sa.text("SELECT household_id FROM category WHERE lower(name) = lower(:name)"),
            {"name": CATEGORY_NAME},
        ).all()
    }
    insert = sa.text(
        """
        INSERT INTO category
            (id, household_id, parent_id, name, kind, is_essential,
             exclude_from_reports, color)
        VALUES
            (:id, :household_id, NULL, :name, 'expense', false, false, :color)
        """
    )
    for household_id in household_ids:
        if household_id in have_it:
            continue
        bind.execute(
            insert,
            {
                "id": uuid.uuid4(),
                "household_id": household_id,
                "name": CATEGORY_NAME,
                "color": CATEGORY_COLOR,
            },
        )


def downgrade() -> None:
    # Deliberately a no-op. A category the migration inserted may already have
    # transactions, budgets and rules pointing at it; deleting it on downgrade
    # would orphan real household data to undo a purely additive change.
    pass
