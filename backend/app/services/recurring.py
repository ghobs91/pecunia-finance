"""Recurring-rule lifecycle: confirm a detected candidate, dismiss it, and keep
the historical transactions linked.

Detection (app/analytics/recurring.py) is purely statistical and deliberately
does not write anything: a grouping of three similar charges is a *candidate*,
not a subscription. This module is the only place that turns a candidate into a
`RecurringTransactionRule`, so the cash projection
(`app/analytics/reserves.py`) never projects money from a guess.

Dismissals are stored as inactive rules with ``source="dismissed"``. That keeps
the "I already looked at this and it is not recurring" decision durable without
a second table, and it is reversible: re-activating the rule confirms it.
"""

from __future__ import annotations

import calendar
import uuid
from datetime import date, timedelta
from statistics import median

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.imports.csv_import import normalize_text
from app.models.transactions import Merchant, RecurringTransactionRule, Transaction

SOURCE_USER = "user"
SOURCE_DISMISSED = "dismissed"

FREQUENCIES = ("weekly", "biweekly", "monthly", "quarterly", "annually")

# Median gap in days -> frequency. Bands are wide on purpose: pay dates drift.
_FREQUENCY_BANDS: tuple[tuple[range, str], ...] = (
    (range(0, 11), "weekly"),
    (range(11, 21), "biweekly"),
    (range(21, 46), "monthly"),
    (range(46, 200), "quarterly"),
    (range(200, 800), "annually"),
)


def next_expected_date(last: date, frequency: str, day_of_month: int | None = None) -> date | None:
    """The single definition of "when is this charge due next"."""
    if frequency == "weekly":
        return last + relativedelta(weeks=1)
    if frequency == "biweekly":
        return last + relativedelta(weeks=2)
    if frequency == "monthly":
        nxt = last + relativedelta(months=1)
        if day_of_month:
            nxt = nxt.replace(day=min(day_of_month, calendar.monthrange(nxt.year, nxt.month)[1]))
        return nxt
    if frequency == "quarterly":
        return last + relativedelta(months=3)
    if frequency == "annually":
        return last + relativedelta(years=1)
    return None


def infer_frequency(dates: list[date]) -> str | None:
    """Guess a cadence from the gaps between observed charges.

    Returns None when there is not enough history to say anything honest, so the
    caller can ask the user instead of defaulting to "monthly".
    """
    ordered = sorted(dates)
    if len(ordered) < 2:
        return None
    gaps = [(b - a).days for a, b in zip(ordered, ordered[1:]) if (b - a).days > 0]
    if not gaps:
        return None
    gap = round(median(gaps))
    for band, frequency in _FREQUENCY_BANDS:
        if gap in band:
            return frequency
    return None


def _candidate_transactions(
    db: Session,
    household_id: uuid.UUID,
    *,
    account_id: uuid.UUID | None,
    merchant_id: uuid.UUID | None,
    name: str | None,
):
    stmt = select(Transaction).where(
        Transaction.household_id == household_id,
        Transaction.is_transfer.is_(False),
    )
    if account_id:
        stmt = stmt.where(Transaction.account_id == account_id)
    if merchant_id:
        stmt = stmt.where(Transaction.merchant_id == merchant_id)
    return db.scalars(stmt).all()


def _text_matches(transaction: Transaction, pattern: str) -> bool:
    needle = normalize_text(pattern)
    if not needle:
        return False
    haystacks = (
        normalize_text(transaction.payee or ""),
        normalize_text(transaction.original_description or ""),
    )
    return any(needle in hay for hay in haystacks)


def rule_matches_candidate(
    rule: RecurringTransactionRule,
    *,
    account_id: uuid.UUID | None,
    merchant_id: uuid.UUID | None,
    name: str | None,
) -> bool:
    """Does `rule` already cover this detected candidate?"""
    if rule.account_id is not None and account_id is not None and rule.account_id != account_id:
        return False
    if rule.merchant_id is not None and merchant_id is not None:
        return rule.merchant_id == merchant_id
    if rule.merchant_id is not None and merchant_id is None:
        return False
    if rule.description_pattern and name:
        return normalize_text(rule.description_pattern) == normalize_text(name)
    return False


def link_transactions(db: Session, rule: RecurringTransactionRule) -> int:
    """Point historical matches at the rule so the refresh job can maintain
    `last_matched_date`/`next_expected_date` for it."""
    if not rule.description_pattern and not rule.merchant_id:
        return 0
    linked = 0
    for txn in _candidate_transactions(
        db,
        rule.household_id,
        account_id=rule.account_id,
        merchant_id=rule.merchant_id,
        name=rule.description_pattern,
    ):
        matches = bool(rule.merchant_id) or _text_matches(txn, rule.description_pattern or "")
        if not matches or txn.recurring_rule_id == rule.id:
            continue
        txn.recurring_rule_id = rule.id
        linked += 1
    return linked


def candidate_facts(
    db: Session,
    household_id: uuid.UUID,
    *,
    account_id: uuid.UUID | None,
    merchant_id: uuid.UUID | None,
    name: str | None,
) -> dict:
    """Deterministic facts about a candidate, used to prefill the confirmation
    form instead of asking the user to type what we already know."""
    txns = [
        t
        for t in _candidate_transactions(
            db, household_id, account_id=account_id, merchant_id=merchant_id, name=name
        )
        if (merchant_id and t.merchant_id == merchant_id)
        or (not merchant_id and name and _text_matches(t, name))
    ]
    expenses = [t for t in txns if t.amount < 0]
    basis = expenses or txns
    dates = [t.posted_date for t in basis]
    amounts = [float(t.amount) for t in basis]
    categories = [t.category_id for t in basis if t.category_id]
    return {
        "transaction_count": len(basis),
        "average_amount": round(sum(amounts) / len(amounts), 2) if amounts else None,
        "last_date": max(dates).isoformat() if dates else None,
        "suggested_frequency": infer_frequency(dates),
        "suggested_day_of_month": max(dates).day if dates else None,
        "suggested_category_id": categories[-1] if categories else None,
    }


def confirm_candidate(
    db: Session,
    household_id: uuid.UUID,
    *,
    account_id: uuid.UUID | None,
    merchant_id: uuid.UUID | None,
    name: str,
    expected_amount: float | None = None,
    frequency: str | None = None,
    day_of_month: int | None = None,
    category_id: uuid.UUID | None = None,
    amount_tolerance: float | None = None,
) -> RecurringTransactionRule:
    facts = candidate_facts(
        db, household_id, account_id=account_id, merchant_id=merchant_id, name=name
    )
    resolved_frequency = frequency or facts["suggested_frequency"] or "monthly"
    amount = expected_amount if expected_amount is not None else facts["average_amount"]
    rule = RecurringTransactionRule(
        household_id=household_id,
        account_id=account_id,
        merchant_id=merchant_id,
        category_id=category_id or facts["suggested_category_id"],
        description_pattern=name,
        expected_amount=amount,
        amount_tolerance=amount_tolerance if amount_tolerance is not None else 2.00,
        frequency=resolved_frequency,
        day_of_month=day_of_month or facts["suggested_day_of_month"],
        confidence=1.0,
        source=SOURCE_USER,
        is_active=True,
    )
    if facts["last_date"]:
        last = date.fromisoformat(facts["last_date"])
        rule.last_matched_date = last
        rule.next_expected_date = next_expected_date(last, resolved_frequency, rule.day_of_month)
    db.add(rule)
    db.flush()
    link_transactions(db, rule)
    db.commit()
    db.refresh(rule)
    return rule


def dismiss_candidate(
    db: Session,
    household_id: uuid.UUID,
    *,
    account_id: uuid.UUID | None,
    merchant_id: uuid.UUID | None,
    name: str,
) -> RecurringTransactionRule:
    """Remember "not recurring" so the candidate stops coming back."""
    existing = [
        r
        for r in db.scalars(
            select(RecurringTransactionRule).where(
                RecurringTransactionRule.household_id == household_id,
                RecurringTransactionRule.is_active.is_(False),
                RecurringTransactionRule.source == SOURCE_DISMISSED,
            )
        ).all()
        if rule_matches_candidate(
            r, account_id=account_id, merchant_id=merchant_id, name=name
        )
    ]
    if existing:
        rule = existing[0]
    else:
        rule = RecurringTransactionRule(
            household_id=household_id,
            account_id=account_id,
            merchant_id=merchant_id,
            description_pattern=name,
            frequency="monthly",
            confidence=0.0,
            source=SOURCE_DISMISSED,
            is_active=False,
        )
        db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def reactivate(db: Session, rule: RecurringTransactionRule) -> RecurringTransactionRule:
    """Un-dismiss (or un-pause) a rule and treat it as user-confirmed."""
    rule.is_active = True
    if rule.source != SOURCE_USER:
        rule.source = SOURCE_USER
    if rule.expected_amount and not rule.day_of_month:
        rule.day_of_month = None
    if rule.last_matched_date:
        rule.next_expected_date = next_expected_date(
            rule.last_matched_date, rule.frequency, rule.day_of_month
        )
    db.commit()
    db.refresh(rule)
    return rule


def rule_anomaly(rule: RecurringTransactionRule, today: date) -> str | None:
    """Human-readable status used by the UI; None when nothing is wrong."""
    if not rule.is_active:
        return "paused" if rule.source != SOURCE_DISMISSED else "dismissed"
    if rule.next_expected_date is None:
        return "no_next_date"
    if rule.next_expected_date < today - timedelta(days=7):
        return "overdue"
    if rule.last_matched_date and (today - rule.last_matched_date).days > 62:
        return "stale"
    return None


def merchant_name(db: Session, merchant_id: uuid.UUID | None) -> str | None:
    if not merchant_id:
        return None
    merchant = db.get(Merchant, merchant_id)
    return merchant.name if merchant else None
