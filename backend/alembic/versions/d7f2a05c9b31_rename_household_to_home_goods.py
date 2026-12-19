"""rename the Household category to Home Goods

"Household" read as if it were the cost of the house itself, which is what
"Housing" already covers (rent/mortgage). The category is for things bought
*for* the home — furniture, tools, housewares — so it is renamed in place to
keep every transaction, split, budget and rule that already points at it.

Households that already renamed or deleted it themselves are left alone: this
is a rename, not a re-creation, so a category someone removed stays removed.

Revision ID: d7f2a05c9b31
Revises: c4e8b17d2a95
Create Date: 2026-12-06 06:35:00

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d7f2a05c9b31"
down_revision: Union[str, None] = "c4e8b17d2a95"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_NAME = "Household"
NEW_NAME = "Home Goods"


def upgrade() -> None:
    bind = op.get_bind()
    have_new = {
        row
        for (row,) in bind.execute(
            sa.text("SELECT household_id FROM category WHERE lower(name) = lower(:name)"),
            {"name": NEW_NAME},
        ).all()
    }
    old_rows = bind.execute(
        sa.text("SELECT id, household_id FROM category WHERE lower(name) = lower(:name)"),
        {"name": OLD_NAME},
    ).all()
    for category_id, household_id in old_rows:
        if household_id in have_new:
            continue
        bind.execute(
            sa.text("UPDATE category SET name = :new_name WHERE id = :id"),
            {"new_name": NEW_NAME, "id": category_id},
        )


def downgrade() -> None:
    # Rename back, but never clobber a category the household created under the
    # old name in the meantime.
    bind = op.get_bind()
    taken = {
        row
        for (row,) in bind.execute(
            sa.text("SELECT household_id FROM category WHERE lower(name) = lower(:name)"),
            {"name": OLD_NAME},
        ).all()
    }
    for category_id, household_id in bind.execute(
        sa.text("SELECT id, household_id FROM category WHERE lower(name) = lower(:name)"),
        {"name": NEW_NAME},
    ).all():
        if household_id in taken:
            continue
        bind.execute(
            sa.text("UPDATE category SET name = :old_name WHERE id = :id"),
            {"old_name": OLD_NAME, "id": category_id},
        )
