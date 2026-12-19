"""move Housing and mortgage categories into one Mortgage transfer category

Mortgage payments belong to the Investing division of the income allocation,
not to spending. The old Housing category mixed them with ordinary housing
costs, so existing households are normalized to a single transfer-kind
Mortgage category: every reference (transactions, splits, merchant defaults,
recurring rules, categorization rules, budgets) follows the category, and the
legacy Housing row is removed.

Revision ID: e1a4c9f2b7d3
Revises: d9a1f3c5e7b2
Create Date: 2026-12-16 10:20:00

"""

from typing import Sequence, Union
import uuid

import sqlalchemy as sa
from alembic import op

revision: str = "e1a4c9f2b7d3"
down_revision: Union[str, None] = "d9a1f3c5e7b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TARGET_NAME = "Mortgage"
TARGET_KIND = "transfer"
TARGET_COLOR = "#0d9488"

# Exact legacy names that represent mortgage costs or the old housing bucket.
LEGACY_NAMES = (
    "housing",
    "mortgage",
    "mortgage principal",
    "mortgage interest",
    "mortgage payment",
    "mortgage payments",
)

REFERENCING_COLUMNS = (
    ("transaction", "category_id"),
    ("transaction_split", "category_id"),
    ("merchant", "default_category_id"),
    ("recurring_transaction_rule", "category_id"),
    ("categorization_rule", "category_id"),
    ("budget", "category_id"),
)


def upgrade() -> None:
    bind = op.get_bind()
    placeholders = ", ".join(f":name_{i}" for i in range(len(LEGACY_NAMES)))
    params = {f"name_{i}": name for i, name in enumerate(LEGACY_NAMES)}

    rows = bind.execute(
        sa.text(
            f"SELECT id, household_id, name, kind FROM category "
            f"WHERE lower(name) IN ({placeholders})"
        ),
        params,
    ).all()
    if not rows:
        return

    by_household: dict = {}
    for category_id, household_id, name, kind in rows:
        by_household.setdefault(household_id, []).append((category_id, name, kind))

    for household_id, categories in by_household.items():
        target_id = None
        for category_id, name, _kind in categories:
            if (name or "").strip().lower() == TARGET_NAME.lower():
                target_id = category_id
                break

        if target_id is None:
            target_id = uuid.uuid4()
            bind.execute(
                sa.text(
                    "INSERT INTO category "
                    "(id, household_id, name, kind, is_essential, exclude_from_reports, color) "
                    "VALUES (:id, :household_id, :name, :kind, false, false, :color)"
                ),
                {
                    "id": target_id,
                    "household_id": household_id,
                    "name": TARGET_NAME,
                    "kind": TARGET_KIND,
                    "color": TARGET_COLOR,
                },
            )
        else:
            bind.execute(
                sa.text(
                    "UPDATE category SET kind = :kind, is_essential = false WHERE id = :id"
                ),
                {"kind": TARGET_KIND, "id": target_id},
            )

        source_ids = [
            category_id
            for category_id, name, _kind in categories
            if category_id != target_id and (name or "").strip().lower() != TARGET_NAME.lower()
        ]
        if not source_ids:
            continue
        for table, column in REFERENCING_COLUMNS:
            bind.execute(
                sa.text(
                    f"UPDATE {table} SET {column} = :target "
                    f"WHERE {column} IN :sources"
                ).bindparams(sa.bindparam("sources", expanding=True)),
                {"target": target_id, "sources": source_ids},
            )
        bind.execute(
            sa.text("DELETE FROM category WHERE id IN :sources").bindparams(
                sa.bindparam("sources", expanding=True)
            ),
            {"sources": source_ids},
        )


def downgrade() -> None:
    # Data normalization only: the deleted Housing rows and their original
    # category assignments cannot be reconstructed reliably.
    pass
