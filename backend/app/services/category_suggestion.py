"""Deterministic category suggestions from text a statement actually contains.

No model is involved: this is a small, inspectable keyword map used to pre-fill
one-click categorization in the triage inbox and to suggest a category when a
rule is translated from a bank description. A suggestion is always a hint the
user confirms; it never writes a category by itself.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.imports.csv_import import normalize_text
from app.models.transactions import Category, Merchant

# normalized keyword -> household category name (matched against categories
# that actually exist, so a household's custom names are never overwritten)
KEYWORD_CATEGORIES: dict[str, str] = {
    "whole foods": "Groceries",
    "trader joe": "Groceries",
    "safeway": "Groceries",
    "kroger": "Groceries",
    "costco": "Groceries",
    "aldi": "Groceries",
    "grocery": "Groceries",
    "supermarket": "Groceries",
    "restaurant": "Dining Out",
    "cafe": "Dining Out",
    "coffee": "Dining Out",
    "pizza": "Dining Out",
    "grill": "Dining Out",
    "doordash": "Dining Out",
    "uber eats": "Dining Out",
    "chipotle": "Dining Out",
    "starbucks": "Dining Out",
    "shell": "Transportation",
    "chevron": "Transportation",
    "exxon": "Transportation",
    "gas station": "Transportation",
    "uber": "Transportation",
    "lyft": "Transportation",
    "transit": "Transportation",
    "parking": "Transportation",
    "comcast": "Internet & Phone",
    "xfinity": "Internet & Phone",
    "at&t": "Internet & Phone",
    "verizon": "Internet & Phone",
    "t-mobile": "Internet & Phone",
    "spectrum": "Internet & Phone",
    "electric": "Utilities",
    "water bill": "Utilities",
    "utility": "Utilities",
    "pg&e": "Utilities",
    "netflix": "Subscriptions",
    "spotify": "Subscriptions",
    "hulu": "Subscriptions",
    "disney": "Subscriptions",
    "icloud": "Subscriptions",
    "subscription": "Subscriptions",
    "gym": "Fitness",
    "peloton": "Fitness",
    "pharmacy": "Healthcare",
    "clinic": "Healthcare",
    "dental": "Healthcare",
    "hospital": "Healthcare",
    "mortgage": "Mortgage",
    "airbnb": "Travel",
    "airline": "Travel",
    "hotel": "Travel",
    "delta air": "Travel",
    "united air": "Travel",
    "amazon": "Shopping",
    "target": "Shopping",
    "walmart": "Shopping",
    "best buy": "Shopping",
    "home depot": "Home Goods",
    "ikea": "Home Goods",
    "salon": "Personal Care",
    "barber": "Personal Care",
    "geico": "Insurance",
    "state farm": "Insurance",
    "insurance": "Insurance",
}

# suggestion text uses these canonical names; map to aliases households may have
CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "Dining Out": ("dining", "restaurants", "restaurant", "food & dining"),
    "Internet & Phone": ("internet", "phone", "internet & phone"),
    "Transportation": ("transport", "transportation", "gas & fuel", "auto"),
    "Groceries": ("grocery", "groceries"),
    "Utilities": ("utilities", "utility"),
    "Subscriptions": ("subscriptions", "subscription"),
    "Personal Care": ("personal care", "beauty"),
    "Home Goods": ("home goods", "home improvement", "household"),
    "Fitness": ("fitness", "health & fitness"),
}


def _category_lookup(db: Session, household_id: uuid.UUID) -> dict[str, Category]:
    lookup: dict[str, Category] = {}
    for cat in db.scalars(select(Category).where(Category.household_id == household_id)).all():
        lookup[normalize_text(cat.name)] = cat
        for alias in CATEGORY_ALIASES.get(cat.name, ()):
            lookup.setdefault(normalize_text(alias), cat)
    return lookup


def suggest_category(
    db: Session,
    household_id: uuid.UUID,
    *,
    payee: str | None,
    description: str | None,
    merchant_id=None,
) -> tuple[Category | None, str, float]:
    """Return (category, reason, confidence) from merchant default then keywords."""
    if merchant_id:
        merchant = db.get(Merchant, merchant_id)
        if merchant is not None and merchant.household_id == household_id:
            if merchant.default_category_id:
                cat = db.get(Category, merchant.default_category_id)
                if cat is not None and cat.household_id == household_id:
                    return cat, f"merchant default for {merchant.name}", 0.95
    text = normalize_text(f"{payee or ''} {description or ''}")
    if not text:
        return None, "no description text to match", 0.0
    lookup = _category_lookup(db, household_id)
    for keyword, target_name in KEYWORD_CATEGORIES.items():
        if keyword in text:
            cat = lookup.get(normalize_text(target_name))
            if cat is not None and cat.kind == "expense":
                return cat, f"matched '{keyword}' in transaction text", 0.8
    return None, "no deterministic keyword match", 0.0
