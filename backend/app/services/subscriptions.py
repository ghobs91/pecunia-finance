"""Subscription tracking built from confirmed recurring rules.

Subscriptions are recurring expenses viewed through a spending lens: what they
cost per month/year, whether the latest charge is higher than the previous one,
and the household's keep/cancel decision. Detection uses only stored rules and
posted transactions; it never guesses a price change from a single charge.
"""

from __future__ import annotations

import statistics
import uuid
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.imports.csv_import import normalize_text
from app.models.transactions import RecurringTransactionRule, Transaction

FREQUENCY_MONTHS = {
    "weekly": 52 / 12,
    "biweekly": 26 / 12,
    "monthly": 1.0,
    "quarterly": 3.0,
    "annually": 12.0,
}
PRICE_CHANGE_MIN_PCT = 0.005  # ignore rounding noise below 0.5%


def _text_matches(rule: RecurringTransactionRule, txn: Transaction) -> bool:
    pattern = normalize_text(rule.description_pattern or "")
    if not pattern:
        return False
    return pattern in normalize_text(f"{txn.payee or ''} {txn.original_description or ''}")


def _rule_transactions(
    db: Session, household_id: uuid.UUID, rule: RecurringTransactionRule
) -> list[Transaction]:
    rows = db.scalars(
        select(Transaction)
        .where(
            Transaction.household_id == household_id,
            Transaction.status == "posted",
            Transaction.is_transfer.is_(False),
            Transaction.amount < 0,
        )
        .order_by(Transaction.posted_date)
    ).all()
    matched = []
    for txn in rows:
        if txn.recurring_rule_id == rule.id or _text_matches(rule, txn):
            matched.append(txn)
    return matched


def price_changes(transactions: list[Transaction]) -> list[dict]:
    """Charges where the amount moved meaningfully from the previous charge."""
    changes = []
    previous = None
    for txn in transactions:
        amount = round(abs(float(txn.amount)), 2)
        if previous is not None and previous > 0:
            pct = (amount - previous) / previous
            if abs(pct) >= PRICE_CHANGE_MIN_PCT:
                changes.append(
                    {
                        "date": txn.posted_date.isoformat(),
                        "transaction_id": str(txn.id),
                        "previous_amount": round(previous, 2),
                        "new_amount": amount,
                        "change_amount": round(amount - previous, 2),
                        "change_pct": round(pct, 4),
                        "direction": "increase" if pct > 0 else "decrease",
                    }
                )
        previous = amount
    return changes


def subscription_row(
    db: Session, household_id: uuid.UUID, rule: RecurringTransactionRule
) -> dict:
    txns = _rule_transactions(db, household_id, rule)
    amounts = [round(abs(float(t.amount)), 2) for t in txns]
    changes = price_changes(txns)
    latest_amount = amounts[-1] if amounts else (
        abs(float(rule.expected_amount)) if rule.expected_amount is not None else 0.0
    )
    median_amount = round(statistics.median(amounts[:-1]), 2) if len(amounts) > 1 else None
    latest_change = changes[-1] if changes else None
    price_increase = bool(latest_change and latest_change["direction"] == "increase")
    price_change = latest_change if price_increase else None
    months = FREQUENCY_MONTHS.get(rule.frequency, 1.0)
    monthly_cost = latest_amount / months
    return {
        "rule_id": str(rule.id),
        "name": rule.description_pattern or "Subscription",
        "merchant_id": str(rule.merchant_id) if rule.merchant_id else None,
        "category_id": str(rule.category_id) if rule.category_id else None,
        "frequency": rule.frequency,
        "expected_amount": latest_amount,
        "monthly_cost": round(monthly_cost, 2),
        "yearly_cost": round(monthly_cost * 12, 2),
        "triage_status": rule.triage_status or "undecided",
        "notes": rule.notes,
        "charge_count": len(txns),
        "first_charge_date": txns[0].posted_date.isoformat() if txns else None,
        "last_charge_date": txns[-1].posted_date.isoformat() if txns else None,
        "next_expected_date": rule.next_expected_date.isoformat() if rule.next_expected_date else None,
        "median_previous_amount": median_amount,
        "price_increase": price_change,
        "price_changes": changes[-6:],
        "is_price_increase": price_increase,
        "is_active": rule.is_active,
    }


def list_subscriptions(db: Session, household_id: uuid.UUID) -> dict:
    rules = db.scalars(
        select(RecurringTransactionRule)
        .where(
            RecurringTransactionRule.household_id == household_id,
            RecurringTransactionRule.is_active.is_(True),
        )
        .order_by(RecurringTransactionRule.created_at)
    ).all()
    # A subscription is an active rule on a monthly-ish cadence; weekly rules
    # are usually payroll or transfers, but still shown because the household
    # may track them intentionally.
    rows = [
        subscription_row(db, household_id, rule)
        for rule in rules
        if rule.frequency in FREQUENCY_MONTHS
    ]
    rows.sort(key=lambda r: (r["is_price_increase"], r["monthly_cost"]), reverse=True)
    active = [r for r in rows if r["is_active"]]
    return {
        "as_of": date.today().isoformat(),
        "subscriptions": rows,
        "metrics": {
            "count": len(active),
            "monthly_total": round(sum(r["monthly_cost"] for r in active), 2),
            "yearly_total": round(sum(r["yearly_cost"] for r in active), 2),
            "marked_cancel_monthly": round(
                sum(r["monthly_cost"] for r in active if r["triage_status"] == "cancel"), 2
            ),
            "marked_keep_count": sum(1 for r in active if r["triage_status"] == "keep"),
            "marked_cancel_count": sum(1 for r in active if r["triage_status"] == "cancel"),
            "undecided_count": sum(1 for r in active if r["triage_status"] == "undecided"),
            "price_increase_count": sum(1 for r in active if r["is_price_increase"]),
        },
    }
