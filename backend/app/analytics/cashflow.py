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
    stmt = select(func.sum(Transaction.amount), func.count(Transaction.id)).where(
        Transaction.household_id == household_id,
        Transaction.posted_date >= start_date,
        Transaction.posted_date <= end_date,
        Transaction.is_transfer.is_(False),
        Transaction.status == "posted",
        Transaction.account_id.in_(included_ids),
    )
    if not included_ids:
        return 0.0, 0.0, 0
    row = db.execute(stmt).one()
    float(row[0] or 0)
    income = float(
        db.scalar(
            select(func.sum(Transaction.amount)).where(
                Transaction.household_id == household_id,
                Transaction.posted_date >= start_date,
                Transaction.posted_date <= end_date,
                Transaction.is_transfer.is_(False),
                Transaction.status == "posted",
                Transaction.amount > 0,
                Transaction.account_id.in_(included_ids),
            )
        )
        or 0
    )
    expenses = float(
        db.scalar(
            select(func.sum(Transaction.amount)).where(
                Transaction.household_id == household_id,
                Transaction.posted_date >= start_date,
                Transaction.posted_date <= end_date,
                Transaction.is_transfer.is_(False),
                Transaction.status == "posted",
                Transaction.amount < 0,
                Transaction.account_id.in_(included_ids),
            )
        )
        or 0
    )
    return income, expenses, int(row[1] or 0)


def month_keys(start_date: date, end_date: date) -> list[str]:
    """Every calendar month (``YYYY-MM``) touched by the range, in order."""
    keys: list[str] = []
    year, month = start_date.year, start_date.month
    while (year, month) <= (end_date.year, end_date.month):
        keys.append(f"{year:04d}-{month:02d}")
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return keys


def period_coverage(
    db: Session, household_id, included_ids, *, start_date: date, end_date: date
) -> dict:
    """How much of the requested window actually has data behind it.

    A range like "this year" says nothing about whether the household *has* a
    year of history — a connector that was linked in August yields four months,
    and reporting that as annual income silently undercounts by two thirds.
    """
    months = month_keys(start_date, end_date)
    empty = {
        "coverage_start": None,
        "coverage_end": None,
        "months_in_range": len(months),
        "months_with_data": 0,
        "missing_months": months,
        "months_with_income": 0,
        "income_starts": None,
    }
    if not included_ids:
        return empty

    first, last = db.execute(
        select(func.min(Transaction.posted_date), func.max(Transaction.posted_date)).where(
            Transaction.household_id == household_id,
            Transaction.status == "posted",
            Transaction.account_id.in_(included_ids),
        )
    ).one()
    if first is None:
        return empty

    present = {
        d.strftime("%Y-%m")
        for d in db.scalars(
            select(Transaction.posted_date)
            .where(
                Transaction.household_id == household_id,
                Transaction.posted_date >= start_date,
                Transaction.posted_date <= end_date,
                Transaction.status == "posted",
                Transaction.account_id.in_(included_ids),
            )
            .distinct()
        )
    }
    missing = [key for key in months if key not in present]
    income_months: set[str] = set()
    first_income: date | None = None
    for posted in db.scalars(
        select(Transaction.posted_date).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start_date,
            Transaction.posted_date <= end_date,
            Transaction.status == "posted",
            Transaction.is_transfer.is_(False),
            Transaction.amount > 0,
            Transaction.account_id.in_(included_ids),
        )
    ):
        income_months.add(posted.strftime("%Y-%m"))
        if first_income is None or posted < first_income:
            first_income = posted
    return {
        "coverage_start": first.isoformat(),
        "coverage_end": last.isoformat(),
        "months_in_range": len(months),
        "months_with_data": len(months) - len(missing),
        "missing_months": missing,
        "months_with_income": len(income_months),
        "income_starts": first_income.isoformat() if first_income else None,
    }


def calculate_cash_flow(db: Session, household_id, *, start_date: date, end_date: date) -> dict:
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    included, excluded = scope_accounts(db, household_id)
    income, expenses, txn_count = _cash_flow_rows(
        db, household_id, start_date, end_date, [a.id for a in included]
    )
    coverage = period_coverage(
        db,
        household_id,
        [a.id for a in included],
        start_date=start_date,
        end_date=end_date,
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
    if coverage["months_with_data"] < coverage["months_in_range"]:
        caveats.append(
            f"Transactions exist for {coverage['months_with_data']} of "
            f"{coverage['months_in_range']} months in this range (data starts "
            f"{coverage['coverage_start']}) and income appears in "
            f"{coverage['months_with_income']} of them (first {coverage['income_starts']}); "
            "the totals cover only the months with data."
        )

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
            **coverage,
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
        caveats.append(
            "Savings rate is undefined when income is zero or negative; reported as null."
        )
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
            "coverage_start": m["coverage_start"],
            "coverage_end": m["coverage_end"],
            "months_in_range": m["months_in_range"],
            "months_with_data": m["months_with_data"],
            "missing_months": m["missing_months"],
            "months_with_income": m["months_with_income"],
            "income_starts": m["income_starts"],
        },
        caveats=caveats,
        methodology=(
            "Savings rate = (income - expenses) / income over the period, using the "
            "transfer-excluded cash-flow definition. See calculate_cash_flow methodology."
        ),
    ).as_dict()
