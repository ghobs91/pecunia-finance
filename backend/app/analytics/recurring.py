"""Recurring expense detection (deterministic candidate discovery).

The analytics function only detects and reports candidates; persisting a
rule is a separate, user-confirmed service action.
"""


from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    money,
    month_key,
    safe_div,
    scope_accounts,
    today_utc,
)
from app.models.transactions import Merchant, RecurringTransactionRule, Transaction


def detect_recurring_expenses(db: Session, household_id, *, lookback_months: int = 12) -> dict:
    """Find expense groups (same account + merchant/payee) that repeat across
    distinct months with low amount variance. Purely statistical."""
    today = today_utc()
    start = (today - relativedelta(months=lookback_months)).replace(day=1)
    included, excluded = scope_accounts(db, household_id)
    ids = [a.id for a in included]

    txns = db.scalars(
        select(Transaction).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start,
            Transaction.amount < 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.account_id.in_(ids),
        )
    ).all()

    groups: dict[tuple, list[Transaction]] = {}
    for t in txns:
        key = (str(t.account_id), str(t.merchant_id) if t.merchant_id else f"payee:{t.payee}")
        groups.setdefault(key, []).append(t)

    merchants = {str(m.id): m.name for m in db.scalars(
        select(Merchant).where(Merchant.household_id == household_id)
    ).all()}

    # Existing confirmed rules (for overlap reporting).
    existing_rules = db.scalars(
        select(RecurringTransactionRule).where(
            RecurringTransactionRule.household_id == household_id,
            RecurringTransactionRule.is_active.is_(True),
        )
    ).all()

    candidates = []
    for (account_id, key), group in groups.items():
        months = {month_key(t.posted_date) for t in group}
        amounts = [float(t.amount) for t in group]
        mean = sum(amounts) / len(amounts)
        std = (sum((a - mean) ** 2 for a in amounts) / len(amounts)) ** 0.5
        cv = safe_div(abs(std), abs(mean))  # coefficient of variation
        # Recurring-like: >=3 distinct months and low variance (<10%).
        if len(months) >= 3 and cv is not None and cv <= 0.10:
            name = merchants.get(key.removeprefix("payee:"), None) or (
                key.split(":", 1)[1] if key.startswith("payee:") else "unknown"
            )
            candidates.append(
                {
                    "account_id": account_id,
                    "merchant_id": key.removeprefix("payee:") if not key.startswith("payee:") else None,
                    "name": name,
                    "distinct_months": len(months),
                    "transaction_count": len(group),
                    "average_amount": money(mean),
                    "std_dev": money(std),
                    "coefficient_of_variation": money(cv, 4),
                    "last_date": max(t.posted_date for t in group).isoformat(),
                    "latest_transactions": [
                        {"id": str(t.id), "date": t.posted_date.isoformat(), "amount": money(t.amount)}
                        for t in sorted(group, key=lambda x: x.posted_date, reverse=True)[:3]
                    ],
                }
            )

    candidates.sort(key=lambda c: (c["transaction_count"], c["average_amount"] or 0), reverse=True)

    return AnalyticResult(
        name="detect_recurring_expenses",
        inputs={"lookback_months": lookback_months},
        date_range={"start": start.isoformat(), "end": today.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "candidate_count": len(candidates),
            "candidates": candidates,
            "confirmed_rule_count": len(existing_rules),
            "confirmed_rules": [
                {"id": str(r.id), "name": r.description_pattern, "frequency": r.frequency,
                 "expected_amount": money(float(r.expected_amount)) if r.expected_amount else None}
                for r in existing_rules
            ],
        },
        caveats=[
            "Candidates are statistical groupings, not confirmed subscriptions; a user "
            "should confirm before a rule is saved.",
            "Detection requires at least 3 distinct months with amount variance <= 10%.",
        ],
        methodology=(
            "Expense transactions are grouped by account and merchant (or payee). Groups "
            "repeating in >= 3 distinct months with a coefficient of variation <= 10% are "
            "reported as recurring candidates."
        ),
    ).as_dict()
