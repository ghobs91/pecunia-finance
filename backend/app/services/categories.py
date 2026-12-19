"""Starter categories for a brand-new household.

A household registered through the public API starts with no categories at all,
which leaves spending analytics, imports and rules with nothing to assign to.
The demo seed has its own richer set; this module is the minimal, opinionated
starter set every household gets once.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.logging_conf import get_logger
from app.models.transactions import Category

log = get_logger("pecunia.categories")

# (name, kind, is_essential, color)
DEFAULT_CATEGORIES: tuple[tuple[str, str, bool, str | None], ...] = (
    ("Salary", "income", False, "#16a34a"),
    ("Interest & Dividends", "income", False, "#22c55e"),
    ("Mortgage", "transfer", False, "#0d9488"),
    ("Groceries", "expense", True, "#059669"),
    ("Utilities", "expense", True, "#d97706"),
    ("Internet & Phone", "expense", True, "#7c3aed"),
    ("Insurance", "expense", True, "#0891b2"),
    ("Transportation", "expense", True, "#64748b"),
    ("Healthcare", "expense", True, "#dc2626"),
    ("Dining Out", "expense", False, "#f59e0b"),
    ("Entertainment", "expense", False, "#ec4899"),
    ("Shopping", "expense", False, "#f97316"),
    ("Subscriptions", "expense", False, "#8b5cf6"),
    ("Travel", "expense", False, "#0ea5e9"),
    ("Fitness", "expense", False, "#10b981"),
    # Haircuts, nails, spa, grooming: discretionary, and neither "Shopping" nor
    # "Healthcare" describes it well enough to report on.
    ("Personal Care", "expense", False, "#c026d3"),
    ("Pets", "expense", False, "#a855f7"),
    ("Childcare", "expense", True, "#db2777"),
    ("Taxes", "expense", True, "#b91c1c"),
    ("Loan Payments", "expense", True, "#4b5563"),
    ("Education", "expense", False, "#4f46e5"),
    # Things bought *for* the home (furniture, tools, housewares).
    ("Home Goods", "expense", False, "#0f766e"),
    ("Internal Transfer", "transfer", False, "#94a3b8"),
)


def ensure_default_categories(db: Session, household_id: UUID) -> int:
    """Create any missing starter category for the household. Returns how many were added."""
    existing = {
        name
        for (name,) in db.execute(
            select(Category.name).where(Category.household_id == household_id)
        ).all()
    }
    created = 0
    for name, kind, essential, color in DEFAULT_CATEGORIES:
        if name in existing:
            continue
        db.add(
            Category(
                household_id=household_id,
                name=name,
                kind=kind,
                is_essential=essential,
                color=color,
            )
        )
        created += 1
    if created:
        db.flush()
        log.info("default_categories_created", household_id=str(household_id), created=created)
    return created
