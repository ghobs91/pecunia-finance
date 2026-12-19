"""classify starter categories as essential and backfill Taxes / Loan Payments

Spending is now split into essential and non-essential groups. New households
get Taxes and Loan Payments as essential starter categories. Existing
households need those categories added, and any known essential category they
created manually needs its essential flag set so it lands in the right group.
We only ever set the flag to true here: a category a household deliberately
marked essential (for example Education) keeps that choice.

Revision ID: f2b5d8c1a4e7
Revises: e1a4c9f2b7d3
Create Date: 2026-12-17 06:45:00

"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f2b5d8c1a4e7"
down_revision: Union[str, None] = "e1a4c9f2b7d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW_CATEGORIES = (
    ("Taxes", "#b91c1c"),
    ("Loan Payments", "#4b5563"),
)

ESSENTIAL_NAMES = (
    "groceries",
    "utilities",
    "internet & phone",
    "insurance",
    "transportation",
    "healthcare",
    "childcare",
    "taxes",
    "loan payments",
    "bill payments",
    "rent",
)


def upgrade() -> None:
    bind = op.get_bind()
    household_ids = bind.execute(sa.text("SELECT id FROM household")).scalars().all()

    insert = sa.text(
        """
        INSERT INTO category
            (id, household_id, parent_id, name, kind, is_essential,
             exclude_from_reports, color)
        VALUES
            (:id, :household_id, NULL, :name, 'expense', true, false, :color)
        """
    )
    for name, color in NEW_CATEGORIES:
        have_it = {
            row
            for (row,) in bind.execute(
                sa.text("SELECT household_id FROM category WHERE lower(name) = lower(:name)"),
                {"name": name},
            ).all()
        }
        for household_id in household_ids:
            if household_id in have_it:
                continue
            bind.execute(
                insert,
                {
                    "id": uuid.uuid4(),
                    "household_id": household_id,
                    "name": name,
                    "color": color,
                },
            )

    placeholders = ", ".join(f":name_{i}" for i in range(len(ESSENTIAL_NAMES)))
    params = {f"name_{i}": name for i, name in enumerate(ESSENTIAL_NAMES)}
    bind.execute(
        sa.text(
            f"UPDATE category SET is_essential = true "
            f"WHERE lower(name) IN ({placeholders})"
        ),
        params,
    )


def downgrade() -> None:
    # Deliberately a no-op. A category the migration inserted may already have
    # transactions, budgets and rules pointing at it, and unsetting essential
    # flags would overwrite choices the household has since made.
    pass
