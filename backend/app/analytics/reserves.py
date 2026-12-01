"""Cash-reserve position, month-end projection, and cash-allocation summary."""

from datetime import date

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    latest_snapshot_for_accounts,
    money,
    safe_div,
    scope_accounts,
    today_utc,
)
from app.analytics.spending import calculate_essential_monthly_spend
from app.models.accounts import FinancialAccount
from app.models.planning import CashReservePolicy
from app.models.transactions import RecurringTransactionRule, Transaction


def _get_policy(db: Session, household_id) -> CashReservePolicy | None:
    return db.scalar(select(CashReservePolicy).where(CashReservePolicy.household_id == household_id))


def _reserve_accounts(db: Session, household_id, policy) -> list[FinancialAccount]:
    if policy is not None and policy.included_account_types:
        included, _ = scope_accounts(
            db, household_id, account_types=list(policy.included_account_types), include_closed=False
        )
    else:
        included, _ = scope_accounts(
            db, household_id, account_types=["checking", "savings", "money_market", "certificate_of_deposit"]
        )
    return included


def calculate_emergency_fund_position(db: Session, household_id, *, target_months: float | None = None) -> dict:
    policy = _get_policy(db, household_id)
    months = target_months if target_months is not None else (
        float(policy.target_months) if policy else 6.0
    )
    essential = calculate_essential_monthly_spend(db, household_id)
    essential_monthly = essential["metrics"]["average_essential_monthly_spend"] or 0.0

    included = _reserve_accounts(db, household_id, policy)
    _, excluded = scope_accounts(db, household_id)
    balances = latest_snapshot_for_accounts(db, [a.id for a in included], today_utc())
    reserve = 0.0
    account_rows = []
    for a in included:
        bal = balances.get(str(a.id))
        if bal is None:
            bal = float(a.current_balance or 0)
        reserve += bal
        account_rows.append({**account_dict(a), "balance": money(bal)})

    target = months * essential_monthly
    surplus = reserve - target
    months_covered = safe_div(reserve, essential_monthly) if essential_monthly else None

    return AnalyticResult(
        name="calculate_emergency_fund_position",
        inputs={"target_months": months},
        date_range={"start": None, "end": today_utc().isoformat()},
        included_accounts=account_rows,
        excluded_accounts=excluded,
        metrics={
            "cash_reserve": money(reserve),
            "essential_monthly_spend": money(essential_monthly),
            "target_months": money(months, 2),
            "emergency_fund_target": money(target),
            "surplus_vs_target": money(surplus),
            "months_covered": money(months_covered, 2) if months_covered is not None else None,
        },
        caveats=[
            "Cash reserve includes only balances in the configured account types "
            "(default: checking, savings, money market, CDs).",
            "Essential monthly spend is an average of trailing complete months; see "
            "calculate_essential_monthly_spend.",
            "This is a planning estimate, not a promise about future balances.",
        ],
        methodology=(
            "Emergency-fund target = target_months × average essential monthly spend. "
            "Position = cash reserve − target. Months covered = reserve ÷ essential "
            "monthly spend."
        ),
    ).as_dict()


def project_month_end_cash_balance(db: Session, household_id, *, as_of_date: date | None = None) -> dict:
    """Deterministic projection: current cash + expected income − expected expenses
    through month end, using recurring rules and trailing averages."""
    today = as_of_date or today_utc()
    month_end = date(today.year, today.month, 1) + relativedelta(months=1, days=-1)
    days_left = (month_end - today).days
    policy = _get_policy(db, household_id)
    included = _reserve_accounts(db, household_id, policy)
    _, excluded = scope_accounts(db, household_id)
    balances = latest_snapshot_for_accounts(db, [a.id for a in included], today)
    current_cash = sum(
        (balances.get(str(a.id)) if balances.get(str(a.id)) is not None else float(a.current_balance or 0))
        for a in included
    )

    # Upcoming obligations from active recurring rules with negative expected amounts.
    rules = db.scalars(
        select(RecurringTransactionRule).where(
            RecurringTransactionRule.household_id == household_id,
            RecurringTransactionRule.is_active.is_(True),
            RecurringTransactionRule.expected_amount < 0,
        )
    ).all()
    upcoming = [
        {"rule_id": str(r.id), "name": r.description_pattern,
         "next_expected_date": r.next_expected_date.isoformat() if r.next_expected_date else None,
         "expected_amount": money(float(r.expected_amount))}
        for r in rules
        if r.next_expected_date and today <= r.next_expected_date <= month_end
    ]
    upcoming_total = sum(r["expected_amount"] for r in upcoming)  # negative

    # Trailing averages (complete months only, via essential-spend style windows).
    month_start = today.replace(day=1)
    prev_end = month_start - relativedelta(days=1)
    prev_start = (prev_end - relativedelta(months=5)).replace(day=1)
    inc_stmt = select(Transaction).where(
        Transaction.household_id == household_id,
        Transaction.posted_date >= prev_start,
        Transaction.posted_date <= prev_end,
        Transaction.is_transfer.is_(False),
        Transaction.status == "posted",
    )
    hist = db.scalars(inc_stmt).all()
    incomes = [float(t.amount) for t in hist if t.amount > 0]
    expenses = [float(t.amount) for t in hist if t.amount < 0]
    avg_income = sum(incomes) / 6 if incomes else 0.0
    avg_expense = sum(expenses) / 6 if expenses else 0.0

    # Expected remaining income: recurring positive rules + prorated average income.
    income_rules = db.scalars(
        select(RecurringTransactionRule).where(
            RecurringTransactionRule.household_id == household_id,
            RecurringTransactionRule.is_active.is_(True),
            RecurringTransactionRule.expected_amount > 0,
        )
    ).all()
    upcoming_income = sum(
        float(r.expected_amount) for r in income_rules
        if r.next_expected_date and today <= r.next_expected_date <= month_end
    )
    days_in_month = (month_end - month_start).days + 1
    expected_income = upcoming_income + (avg_income * days_left / days_in_month if days_in_month else 0)
    # Average expense already excludes upcoming obligations to avoid double counting:
    avg_expense_ex_obligations = avg_expense - (upcoming_total / 6)
    expected_expenses = upcoming_total + (avg_expense_ex_obligations * days_left / days_in_month if days_in_month else 0)

    projected = current_cash + expected_income + expected_expenses  # expenses negative

    return AnalyticResult(
        name="project_month_end_cash_balance",
        inputs={"as_of_date": today.isoformat()},
        date_range={"start": today.isoformat(), "end": month_end.isoformat()},
        included_accounts=[{**account_dict(a), "balance": money(
            balances.get(str(a.id)) if balances.get(str(a.id)) is not None else float(a.current_balance or 0)
        )} for a in included],
        excluded_accounts=excluded,
        metrics={
            "current_cash": money(current_cash),
            "days_remaining_in_month": days_left,
            "upcoming_obligations": upcoming,
            "upcoming_obligations_total": money(upcoming_total),
            "expected_income_remaining": money(expected_income),
            "expected_expenses_remaining": money(expected_expenses),
            "projected_month_end_cash": money(projected),
            "assumptions": {
                "trailing_months_for_averages": 6,
                "recurring_rules_used": len(upcoming) + sum(
                    1 for r in income_rules
                    if r.next_expected_date and today <= r.next_expected_date <= month_end
                ),
            },
        },
        caveats=[
            "Projection combines known upcoming recurring obligations with prorated "
            "trailing 6-month averages; it is a planning estimate, not a guarantee.",
            "One-off planned expenses are not included unless modeled as recurring rules "
            "or added in the scenario planner.",
            "Income is assumed to continue at its trailing average rate.",
        ],
        methodology=(
            "projected = current cash + expected remaining income − expected remaining "
            "expenses. Expected values are: (a) scheduled recurring rules through month "
            "end, plus (b) trailing 6-month averages prorated for remaining days, with "
            "scheduled obligations netted out of the expense average to avoid double "
            "counting."
        ),
    ).as_dict()


def calculate_cash_allocation_summary(
    db: Session, household_id, *, as_of_date: date | None = None
) -> dict:
    """Cash distribution across checking, savings, money market, CDs, and brokerage.

    `as_of_date` keeps the overview page honest when the selected range ends in
    the past: the balances come from dated snapshots rather than from today.
    """
    today = as_of_date or today_utc()
    included, excluded = scope_accounts(
        db, household_id,
        account_types=["checking", "savings", "money_market", "certificate_of_deposit", "brokerage"],
    )
    balances = latest_snapshot_for_accounts(db, [a.id for a in included], today)

    by_type: dict[str, dict] = {}
    rows = []
    for a in included:
        bal = balances.get(str(a.id))
        if bal is None:
            bal = float(a.current_balance or 0)
        rows.append({**account_dict(a), "balance": money(bal)})
        bucket = by_type.setdefault(a.type, {"total": 0.0, "accounts": []})
        bucket["total"] += bal
        bucket["accounts"].append({"id": str(a.id), "name": a.name, "balance": money(bal)})

    total_cash = sum(v["total"] for k, v in by_type.items() if k != "brokerage")
    total_all = total_cash + by_type.get("brokerage", {"total": 0.0})["total"]

    summary = []
    for t in ["checking", "savings", "money_market", "certificate_of_deposit", "brokerage"]:
        if t in by_type:
            bucket = by_type[t]
            summary.append({
                "type": t,
                "total": money(bucket["total"]),
                "share_of_cash": money(safe_div(bucket["total"], total_cash), 4) if total_cash else None,
                "share_of_total": money(safe_div(bucket["total"], total_all), 4) if total_all else None,
                "accounts": bucket["accounts"],
            })

    return AnalyticResult(
        name="calculate_cash_allocation_summary",
        inputs={},
        date_range={"start": None, "end": today.isoformat()},
        included_accounts=rows,
        excluded_accounts=excluded,
        metrics={
            "total_cash": money(total_cash),
            "total_including_brokerage": money(total_all),
            "by_type": summary,
        },
        caveats=[
            "Brokerage balances are reported as uninvested cash only if the account's "
            "stored balance reflects cash; verify against your statement.",
            "CD values are carried at the latest known balance, not maturity value.",
        ],
        methodology=(
            "Latest known balance per account grouped by account type. Shares are "
            "computed against total cash (brokerage excluded) and against the grand "
            "total including brokerage."
        ),
    ).as_dict()
