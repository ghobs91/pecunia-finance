"""Categorization rules: matching, CRUD helpers, and bulk application.

The matching semantics live here and nowhere else — CSV imports, connector
syncs, and the "apply rules to existing transactions" action all resolve a
category through `resolve_category` so a rule can never behave differently
depending on when it runs.

Resolution order (deterministic):
1. the merchant's default category (an explicit user decision for that payee),
2. active rules ordered by (priority, created_at) whose normalized
   `description_pattern` is a substring of the normalized "payee description".
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.imports.csv_import import normalize_text
from app.models.transactions import CategorizationRule, Category, Merchant, Transaction

# A rule's category wins over an existing "system"/import guess but never over a
# category the user set by hand.
APPLICABLE_SOURCES = ("none",)


def _haystack(payee: str | None, description: str | None) -> str:
    return normalize_text(f"{payee or ''} {description or ''}")


def active_rules(db: Session, household_id: uuid.UUID) -> list[CategorizationRule]:
    return list(
        db.scalars(
            select(CategorizationRule)
            .where(
                CategorizationRule.household_id == household_id,
                CategorizationRule.is_active.is_(True),
            )
            .order_by(CategorizationRule.priority, CategorizationRule.created_at)
        ).all()
    )


def rule_matches(rule: CategorizationRule, payee: str | None, description: str | None) -> bool:
    """Case/punctuation-insensitive substring match on payee or description."""
    haystack = _haystack(payee, description)
    if not haystack:
        return False
    pattern = normalize_text(rule.description_pattern or "")
    return bool(pattern) and pattern in haystack


def first_matching_rule(
    db: Session, household_id: uuid.UUID, payee: str | None, description: str | None
) -> CategorizationRule | None:
    for rule in active_rules(db, household_id):
        if rule_matches(rule, payee, description):
            return rule
    return None


def resolve_category(
    db: Session,
    household_id: uuid.UUID,
    *,
    merchant_id: uuid.UUID | None,
    payee: str | None,
    description: str | None,
) -> tuple[Category | None, str]:
    """Category for a transaction plus how it was chosen ("merchant"/"rule"/"none")."""
    if merchant_id:
        merchant = db.get(Merchant, merchant_id)
        if merchant and merchant.default_category_id:
            cat = db.get(Category, merchant.default_category_id)
            if cat is not None:
                return cat, "merchant"
    rule = first_matching_rule(db, household_id, payee, description)
    if rule is not None:
        cat = db.get(Category, rule.category_id)
        if cat is not None:
            return cat, "rule"
    return None, "none"


def count_matches(
    db: Session, household_id: uuid.UUID, rule: CategorizationRule
) -> int:
    """How many rule-applicable transactions this rule would hit."""
    rows = db.execute(
        select(Transaction.payee, Transaction.original_description, Transaction.category_source).where(
            Transaction.household_id == household_id,
            Transaction.is_transfer.is_(False),
        )
    ).all()
    return sum(
        1
        for payee, description, source in rows
        if (source or "none") in APPLICABLE_SOURCES
        and rule_matches(rule, payee, description)
    )


def apply_rules(
    db: Session,
    household_id: uuid.UUID,
    *,
    transaction_ids: list[uuid.UUID] | None = None,
    rule_ids: list[uuid.UUID] | None = None,
    overwrite: bool = False,
    dry_run: bool = False,
    sample_size: int = 10,
) -> dict:
    """Recategorize transactions that match a rule.

    By default only transactions with no category (`category_source == "none"`)
    are touched, so a curated ledger is never silently rewritten. `overwrite`
    extends the run to import/system guesses but still refuses to touch
    categories the user set by hand.

    Returns counts plus a small sample so the UI can preview before committing.
    """
    allowed_sources = ("none", "import", "system") if overwrite else APPLICABLE_SOURCES

    stmt = select(Transaction).where(
        Transaction.household_id == household_id,
        Transaction.is_transfer.is_(False),
        func.coalesce(Transaction.category_source, "none").in_(allowed_sources),
    )
    if transaction_ids:
        stmt = stmt.where(Transaction.id.in_(transaction_ids))
    rows = db.scalars(stmt.order_by(Transaction.posted_date.desc())).all()

    rules = active_rules(db, household_id)
    if rule_ids:
        wanted = set(rule_ids)
        rules = [r for r in rules if r.id in wanted]

    categories = {c.id: c for c in db.scalars(select(Category).where(Category.household_id == household_id)).all()}
    merchants = {
        m.id: m
        for m in db.scalars(select(Merchant).where(Merchant.household_id == household_id)).all()
    }

    changed: list[tuple[Transaction, Category, str, str]] = []
    for txn in rows:
        haystack = _haystack(txn.payee, txn.original_description)
        if not haystack:
            continue
        # Merchant defaults are explicit user decisions for that payee, so they
        # win over pattern rules exactly as they do during an import. When the
        # caller restricts the run to specific rules, only those rules apply.
        merchant = merchants.get(txn.merchant_id) if txn.merchant_id else None
        merchant_cat = (
            categories.get(merchant.default_category_id)
            if merchant is not None and merchant.default_category_id
            else None
        )
        if merchant_cat is not None and not rule_ids:
            if txn.category_id != merchant_cat.id:
                changed.append((txn, merchant_cat, "merchant", "merchant default"))
            continue
        for rule in rules:
            if not rule_matches(rule, txn.payee, txn.original_description):
                continue
            cat = categories.get(rule.category_id)
            if cat is None:
                continue
            if txn.category_id != cat.id:
                changed.append((txn, cat, str(rule.id), rule.description_pattern or ""))
            break

    sample = [
        {
            "transaction_id": str(txn.id),
            "posted_date": txn.posted_date.isoformat(),
            "payee": txn.payee or txn.original_description,
            "amount": float(txn.amount),
            "category": cat.name,
            "rule": label,
        }
        for txn, cat, _key, label in changed[:sample_size]
    ]

    if not dry_run:
        for txn, cat, _key, _label in changed:
            txn.category_id = cat.id
            txn.category_source = "system"
        db.commit()

    return {
        "evaluated": len(rows),
        "matched": len(changed),
        "dry_run": dry_run,
        "sample": sample,
        "per_rule": _per_rule_counts(changed),
    }


def _per_rule_counts(
    changed: list[tuple[Transaction, Category, str, str]]
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for _txn, _cat, key, _label in changed:
        counts[key] = counts.get(key, 0) + 1
    return counts


def transactions_for_pattern(
    db: Session, household_id: uuid.UUID, pattern: str, *, limit: int = 5
) -> list[Transaction]:
    """Recent transactions a candidate pattern would match (rule-preview aid)."""
    from app.models.transactions import Transaction as Txn

    rule = CategorizationRule(description_pattern=pattern)
    rows = db.scalars(
        select(Txn)
        .where(Txn.household_id == household_id, Txn.is_transfer.is_(False))
        .order_by(Txn.posted_date.desc())
        .limit(500)
    ).all()
    return [t for t in rows if rule_matches(rule, t.payee, t.original_description)][:limit]
