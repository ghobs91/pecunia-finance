"""Cash-flow and savings-rate calculations.

Transfers between internal accounts are always excluded so household
income/expense is not double-counted.
"""

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    is_complete_month,
    money,
    safe_div,
    scope_accounts,
)
from app.models.transactions import Transaction


def _cash_flow_rows(
    db: Session,
    household_id,
    start_date: date,
    end_date: date,
    included_ids,
):
    stmt = (
        select(func.sum(Transaction.amount), func.count(Transaction.id))
        .where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start_date,
            Transaction.posted_date <= end_date,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.account_id.in_(included_ids),
        )
    )
    if not included_ids:
        return 0.0, 0.0, 0
    row = db.execute(stmt).one()
    float(row[0] or 0)
    income = float(db.scalar(
        select(func.sum(Transaction.amount)).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start_date,
            Transaction.posted_date <= end_date,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.amount > 0,
            Transaction.account_id.in_(included_ids),
        )
    ) or 0)
    expenses = float(db.scalar(
        select(func.sum(Transaction.amount)).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start_date,
            Transaction.posted_date <= end_date,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.amount < 0,
            Transaction.account_id.in_(included_ids),
        )
    ) or 0)
    return income, expenses, int(row[1] or 0)


def calculate_cash_flow(db: Session, household_id, *, start_date: date, end_date: date) -> dict:
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    included, excluded = scope_accounts(db, household_id)
    income, expenses, txn_count = _cash_flow_rows(
        db, household_id, start_date, end_date, [a.id for a in included]
    )

    complete = is_complete_month(start_date, end_date)
    caveats = []
    if not complete:
        caveats.append(
            f"The period {start_date.isoformat()}..{end_date.isoformat()} is not a complete "
            "calendar month(s); treat totals as a partial period."
        )
    if txn_count == 0:
        caveats.append("No posted, non-transfer transactions found in this period.")

    return AnalyticResult(
        name="calculate_cash_flow",
        inputs={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "income": money(income),
            "expenses": money(expenses),
            "net_cash_flow": money(income + expenses),
            "transaction_count": txn_count,
            "is_complete_period": complete,
        },
        caveats=caveats,
        methodology=(
            "Income is the sum of positive posted transaction amounts; expenses are the "
            "sum of negative posted amounts. Internal transfers (is_transfer=true) and "
            "pending transactions are excluded. Accounts flagged exclude_from_reports are "
            "excluded from both sides."
        ),
    ).as_dict()


def calculate_savings_rate(db: Session, household_id, *, start_date: date, end_date: date) -> dict:
    result = calculate_cash_flow(db, household_id, start_date=start_date, end_date=end_date)
    m = result["metrics"]
    income = m["income"]
    expenses = m["expenses"]
    net = m["net_cash_flow"]
    rate = safe_div(net, income)
    caveats = list(result["caveats"])
    if income is not None and income <= 0:
        caveats.append("Savings rate is undefined when income is zero or negative; reported as null.")
        rate = None

    return AnalyticResult(
        name="calculate_savings_rate",
        inputs={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=result["included_accounts"],
        excluded_accounts=result["excluded_accounts"],
        metrics={
            "income": income,
            "expenses": expenses,
            "net_cash_flow": net,
            "savings_rate": money(rate, 4) if rate is not None else None,
            "is_complete_period": m["is_complete_period"],
        },
        caveats=caveats,
        methodology=(
            "Savings rate = (income - expenses) / income over the period, using the "
            "transfer-excluded cash-flow definition. See calculate_cash_flow methodology."
        ),
    ).as_dict()
