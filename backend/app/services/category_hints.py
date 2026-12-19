"""Map the bank's own categories onto a household's categories.

A statement export from PNC (and most US banks) tags every row with a coarse
category: ``Utilities``, ``Insurance``, ``Mortgage``, ``Taxes``, ``Phone``,
``Paychecks``. That is the only classification a CSV carries, and it is a
better signal than guessing from the description — ``*4054 PREM COLL GEICO ACH
DEBIT`` is hard to read, ``Insurance`` is not.

Resolution sits at the *weakest* end of the chain on purpose:

1. the merchant's default category (an explicit user decision for that payee),
2. an active pattern rule,
3. the bank's own category hint (this module).

Mapped rows are stored with ``category_source="import"`` so that a later
merchant choice or rule always wins, and a user edit (``"user"``) is never
overwritten. Hints with no sensible counterpart are deliberately dropped rather
than forced into an ill-fitting category.
"""

from __future__ import annotations

import uuid

from app.imports.csv_import import normalize_text
from app.logging_conf import get_logger
from app.models.transactions import Category
from sqlalchemy import select
from sqlalchemy.orm import Session

log = get_logger("pecunia.category_hints")

# Checking-side brokerage contributions are categorised here; the allocation
# treats them as wealth building when the brokerage leg itself is missing.
INVESTMENT_CATEGORY_NAME = "Investments"

# normalized hint -> household category name
HINT_CATEGORY_MAP: dict[str, str] = {
    "paychecks": "Salary",
    "utilities": "Utilities",
    "phone": "Internet & Phone",
    "internet": "Internet & Phone",
    "insurance": "Insurance",
    "mortgage": "Mortgage",
    "taxes": "Taxes",
    "loans": "Loan Payments",
    "entertainment": "Entertainment",
    "childcare": "Childcare",
    "child care": "Childcare",
    "daycare": "Childcare",
    "education": "Education",
    "tuition": "Education",
    # Haircuts, nails, spa, grooming. Some banks file these under "Personal"
    # or "Beauty", which is the same money.
    "personal care": "Personal Care",
    "personal": "Personal Care",
    "beauty": "Personal Care",
    # Hardware stores and homeware are goods for the home, not the cost of it.
    "home improvement": "Home Goods",
    "hardware": "Home Goods",
    # Only genuine account-to-account movements are "Internal Transfer": money
    # sent to a card issuer is a bill, and money sent to a brokerage is an
    # investment contribution. Both still leave the household ledger alone, but
    # they are different things to the person reading the report.
    "transfers": "Internal Transfer",
    "savings": "Internal Transfer",
    "credit card payments": "Bill Payments",
    "securities trades": INVESTMENT_CATEGORY_NAME,
}


# Categories a hint may need that a starter household does not have yet.
# (name, kind, is_essential, color)
HINT_CATEGORY_DEFINITIONS: dict[str, tuple[str, bool, str | None]] = {
    "Taxes": ("expense", True, "#b91c1c"),
    "Mortgage": ("transfer", False, "#0d9488"),
    "Loan Payments": ("expense", True, "#4b5563"),
    "Bill Payments": ("expense", True, "#c2410c"),
    "Childcare": ("expense", True, "#db2777"),
    "Education": ("expense", False, "#4f46e5"),
    "Personal Care": ("expense", False, "#c026d3"),
    "Home Goods": ("expense", False, "#0f766e"),
    # Not spending: the money moved to the household's own brokerage. Kept in a
    # "transfer" kind so it never inflates the expense side, while still being
    # nameable in reports.
    INVESTMENT_CATEGORY_NAME: ("transfer", False, "#0e7490"),
}


def hinted_category_name(category_hint: str | None) -> str | None:
    """Household category name for a bank category, if it has a counterpart."""
    if not category_hint:
        return None
    return HINT_CATEGORY_MAP.get(normalize_text(category_hint))


def hinted_category(
    db: Session, household_id: uuid.UUID, category_hint: str | None
) -> Category | None:
    """The household category a bank's own category maps to.

    Creates the category from ``HINT_CATEGORY_DEFINITIONS`` when the household
    does not have it yet (e.g. ``Taxes``); returns None for hints we do not map.
    """
    name = hinted_category_name(category_hint)
    if name is None:
        return None
    target = normalize_text(name)
    household_id = uuid.UUID(str(household_id))
    for category in db.scalars(select(Category).where(Category.household_id == household_id)):
        if normalize_text(category.name) == target:
            return category
    definition = HINT_CATEGORY_DEFINITIONS.get(name)
    if definition is None:
        return None
    kind, is_essential, color = definition
    category = Category(
        household_id=household_id,
        name=name,
        kind=kind,
        is_essential=is_essential,
        color=color,
    )
    db.add(category)
    db.flush()
    log.info(
        "hint_category_created",
        household_id=str(household_id),
        category=name,
        category_hint=category_hint,
    )
    return category
