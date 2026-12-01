"""Where income goes: wealth building versus spending, by month and year.

The allocation is deliberately deterministic and uses the same account
scope and transaction conventions as the rest of the analytics package:

* income = positive, posted, non-transfer transactions in included accounts;
* wealth = transfers into investment accounts plus mortgage principal repaid;
* spending = posted, non-transfer expenses, with mortgage principal removed
  when the mortgage payment was classified as a Housing/Loan expense;
* cash retained = income - wealth - spending.

When a mortgage payment is recorded only as an internal transfer, the part of
the payment above principal is reported as "Mortgage interest & escrow" so the
diagram still balances.
"""

from __future__ import annotations

import calendar
import re
import uuid
from collections import defaultdict
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    money,
    month_key,
    scope_accounts,
    today_utc,
)
from app.analytics.spending import _category_names, _expense_query
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.enums import INVESTMENT_ACCOUNT_TYPES
from app.models.investments import InvestmentTransaction
from app.models.properties import Property
from app.models.transactions import Category, Transaction, TransactionSplit
from app.services.category_hints import INVESTMENT_CATEGORY_NAME
from app.services.snapshots import balance_series

# Categories that normally contain the mortgage payment. The principal part is
# moved out of spending and into wealth building.
HOUSING_PATTERN = re.compile(r"mortgage|housing|rent|loan|debt", re.IGNORECASE)

INVESTMENT_INFLOW_TYPES = ("contribution", "transfer_in")
INVESTMENT_OUTFLOW_TYPES = ("withdrawal", "transfer_out")


def _month_starts(start: date, end: date) -> list[date]:
    current = date(start.year, start.month, 1)
    months: list[date] = []
    while current <= end:
        months.append(current)
        current = current + relativedelta(months=1)
    return months


def _month_bounds(month: date) -> tuple[date, date]:
    last_day = calendar.monthrange(month.year, month.month)[1]
    return month, date(month.year, month.month, last_day)


def _window_label(start: date, end: date) -> str:
    """Human label for the dates a period actually covers.

    A "2026" bucket computed from a three-month request must not read as a
    calendar-year total, so every period carries the window it was measured on.
    """
    if start.year == end.year:
        return f"{start.strftime('%b')} {start.day} – {end.strftime('%b')} {end.day}, {start.year}"
    return (
        f"{start.strftime('%b')} {start.day}, {start.year} – "
        f"{end.strftime('%b')} {end.day}, {end.year}"
    )


def _income(
    db: Session, household_id, account_ids: list[uuid.UUID], start: date, end: date
) -> float:
    total = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.amount > 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.account_id.in_(account_ids),
        )
    )
    return float(total or 0)


def _expense_totals(
    db: Session,
    household_id,
    account_ids: list[uuid.UUID],
    start: date,
    end: date,
    categories: dict[str, dict],
) -> dict[str, float]:
    """Unsigned expense totals keyed by category name, merging duplicates."""
    txns = _expense_query(db, household_id, start, end, account_ids)
    if not txns:
        return {}

    split_rows = db.scalars(
        select(TransactionSplit).where(
            TransactionSplit.transaction_id.in_([txn.id for txn in txns])
        )
    ).all()
    splits_by_txn: dict[uuid.UUID, list[TransactionSplit]] = defaultdict(list)
    for split in split_rows:
        splits_by_txn[split.transaction_id].append(split)

    totals_by_id: dict[str, float] = defaultdict(float)
    for txn in txns:
        splits = splits_by_txn.get(txn.id)
        if splits:
            pairs = [
                (str(split.category_id) if split.category_id else "uncategorized", float(split.amount))
                for split in splits
            ]
        else:
            pairs = [
                (
                    str(txn.category_id) if txn.category_id else "uncategorized",
                    float(txn.amount),
                )
            ]
        for category_id, amount in pairs:
            totals_by_id[category_id] -= amount

    totals_by_name: dict[str, float] = defaultdict(float)
    for category_id, total in totals_by_id.items():
        name = categories.get(category_id, {}).get("name") or "Uncategorized"
        totals_by_name[name] += total
    return dict(totals_by_name)


def _deduct_housing(by_name: dict[str, float], amount: float) -> float:
    """Remove mortgage principal from the most likely housing categories.

    Returns the amount actually deducted. Never invents a negative category.
    """
    remaining = amount
    applied = 0.0
    candidates = sorted(
        (name for name in by_name if by_name[name] > 0 and HOUSING_PATTERN.search(name)),
        key=lambda name: by_name[name],
        reverse=True,
    )
    for name in candidates:
        if remaining <= 0.005:
            break
        take = min(by_name[name], remaining)
        by_name[name] -= take
        remaining -= take
        applied += take
    return applied


def _investment_accounts(included: list[FinancialAccount]) -> list[FinancialAccount]:
    return [account for account in included if account.type in INVESTMENT_ACCOUNT_TYPES]


def _cash_side_investments(
    db: Session, account_ids: list[uuid.UUID], start: date, end: date
) -> float:
    """Brokerage contributions seen from the cash side.

    A statement import often carries the outflow ("Securities Trades" on the
    checking account) but not the brokerage leg, because connectors expose only
    a few months. Those rows are transfers flagged at import and categorised
    `Investments`; counting them keeps the money from vanishing between
    spending and wealth building.
    """
    if not account_ids:
        return 0.0
    total = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0))
        .join(Transaction.category)
        .where(
            Transaction.account_id.in_(account_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.status == "posted",
            Transaction.is_transfer.is_(True),
            Category.kind == "transfer",
            func.lower(Category.name) == INVESTMENT_CATEGORY_NAME.lower(),
        )
    )
    return abs(float(total or 0))


def _investment_contributions(
    db: Session,
    account_ids: list[uuid.UUID],
    start: date,
    end: date,
    cash_account_ids: list[uuid.UUID] | None = None,
) -> tuple[float, bool]:
    """Net new money into investment accounts.

    Ledger transfers are preferred because they are the actual cash movement.
    For accounts without ledger transfers, explicit contribution/transfer_in
    investment transactions are used instead so seed/import variants still show
    contributions. `buy` rows are internal and never counted.

    When neither exists — the usual case for an imported statement whose
    brokerage side was never connected — the cash-side `Investments` outflows
    are used, so the contribution still shows up as wealth building.
    """
    if not account_ids:
        return _cash_side_investments(db, cash_account_ids or [], start, end), True

    ledger_rows = db.execute(
        select(Transaction.account_id, Transaction.amount).where(
            Transaction.account_id.in_(account_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.is_transfer.is_(True),
            Transaction.status == "posted",
        )
    ).all()
    ledger_total = sum(float(amount or 0) for _, amount in ledger_rows)
    accounts_with_ledger = {account_id for account_id, _ in ledger_rows}

    explicit_total = 0.0
    explicit_accounts = [account_id for account_id in account_ids if account_id not in accounts_with_ledger]
    used_explicit = bool(explicit_accounts)
    if explicit_accounts:
        rows = db.scalars(
            select(InvestmentTransaction).where(
                InvestmentTransaction.account_id.in_(explicit_accounts),
                InvestmentTransaction.trade_date >= start,
                InvestmentTransaction.trade_date <= end,
                InvestmentTransaction.type.in_(
                    INVESTMENT_INFLOW_TYPES + INVESTMENT_OUTFLOW_TYPES
                ),
            )
        ).all()
        for row in rows:
            amount = abs(float(row.amount or 0))
            explicit_total += -amount if row.type in INVESTMENT_OUTFLOW_TYPES else amount

    if ledger_total or explicit_total:
        return max(0.0, ledger_total + explicit_total), used_explicit
    return _cash_side_investments(db, cash_account_ids or [], start, end), True


def _mortgage_accounts(
    db: Session, household_id, included: list[FinancialAccount]
) -> list[FinancialAccount]:
    """Included mortgage accounts, plus mortgages linked to included properties."""
    included_ids = {account.id for account in included}
    linked_ids = set(
        db.scalars(
            select(Property.mortgage_account_id).where(
                Property.household_id == household_id,
                Property.mortgage_account_id.is_not(None),
            )
        ).all()
    )
    if not linked_ids:
        return [account for account in included if account.type == "mortgage"]

    accounts = db.scalars(
        select(FinancialAccount).where(
            FinancialAccount.household_id == household_id,
            FinancialAccount.id.in_(linked_ids),
        )
    ).all()
    return [
        account
        for account in accounts
        if account.id in included_ids or account.type == "mortgage"
    ]


def _mortgage_position(
    db: Session,
    accounts: list[FinancialAccount],
    start: date,
    end: date,
) -> tuple[float, float, bool, bool]:
    """Return (principal repaid, transfer payments, has_history, changed)."""
    if not accounts:
        return 0.0, 0.0, False, False

    account_ids = [account.id for account in accounts]
    opening_day = start - timedelta(days=1)
    principal = 0.0
    changed = False
    for account in accounts:
        opening_series = balance_series(db, account, start=opening_day, end=opening_day)
        closing_series = balance_series(db, account, start=end, end=end)
        opening = opening_series.get(opening_day)
        closing = closing_series.get(end)
        if opening is None or closing is None:
            continue
        delta = abs(float(opening)) - abs(float(closing))
        if abs(delta) > 0.005:
            changed = True
        if delta > 0.005:
            principal += delta

    snapshot_count = db.scalar(
        select(func.count())
        .select_from(AccountBalanceSnapshot)
        .where(AccountBalanceSnapshot.account_id.in_(account_ids))
    )
    ledger_count = db.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.account_id.in_(account_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
        )
    )
    has_history = bool(snapshot_count) or bool(ledger_count)

    payments = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.account_id.in_(account_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.is_transfer.is_(True),
            Transaction.status == "posted",
            Transaction.amount > 0,
        )
    )
    return principal, float(payments or 0), has_history, changed


def _allocation_for_period(
    db: Session,
    household_id,
    included: list[FinancialAccount],
    categories: dict[str, dict],
    investment_ids: list[uuid.UUID],
    mortgage_accounts: list[FinancialAccount],
    *,
    start: date,
    end: date,
    period: str,
    label: str,
    is_partial: bool,
) -> dict:
    account_ids = [account.id for account in included]
    income = _income(db, household_id, account_ids, start, end)
    by_category = _expense_totals(db, household_id, account_ids, start, end, categories)
    raw_spending = sum(by_category.values())

    principal, mortgage_payments, mortgage_history, mortgage_changed = _mortgage_position(
        db, mortgage_accounts, start, end
    )
    applied = _deduct_housing(by_category, principal)

    # A payment recorded only as an internal transfer never reaches the expense
    # ledger; add its non-principal part (interest, escrow, fees) as spending.
    synthesized_interest = 0.0
    if applied <= 0.005 and mortgage_payments > principal + 0.005:
        synthesized_interest = mortgage_payments - principal
        by_category["Mortgage interest & escrow"] = (
            by_category.get("Mortgage interest & escrow", 0.0) + synthesized_interest
        )

    spending_total = sum(by_category.values())
    cash_ids = [account.id for account in included if account.id not in set(investment_ids)]
    investments, _ = _investment_contributions(
        db, investment_ids, start, end, cash_account_ids=cash_ids
    )
    wealth_total = investments + principal
    unallocated = income - wealth_total - spending_total

    caveats: list[str] = []
    if not mortgage_accounts:
        caveats.append(
            "No mortgage account is included, so mortgage principal is not part of wealth building."
        )
    else:
        if not mortgage_history:
            caveats.append(
                "Mortgage accounts have no balance snapshots or transactions in this period; "
                "principal repaid cannot be derived."
            )
        elif not mortgage_changed and principal <= 0.005:
            caveats.append(
                "Mortgage balances did not change in this period, so mortgage principal repaid is zero."
            )
        if principal > 0.005 and applied < principal - 0.005:
            caveats.append(
                f"Only {money(applied)} of {money(principal)} mortgage principal could be matched to "
                "a Housing/Mortgage/Loan spending category; the rest is treated as a transfer."
            )
        if synthesized_interest > 0.005:
            caveats.append(
                "Mortgage payments recorded as transfers were split into principal and "
                "interest/escrow using the change in mortgage balance."
            )

    if unallocated < -0.005:
        caveats.append(
            "Outflows exceeded income in this period, so cash retained is negative."
        )

    category_rows = [
        {"name": name, "total": money(total)}
        for name, total in sorted(by_category.items(), key=lambda item: item[1], reverse=True)
        if total > 0.005
    ]

    window_label = _window_label(start, end)
    if label.isdigit() and (start.month != 1 or end.month != 12):
        caveats = [
            *caveats,
            f"The {label} figure covers {window_label} only, so it is not a full-year total.",
        ]
    return {
        "period": period,
        "label": label,
        "window_label": window_label,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "is_partial": is_partial,
        "income": money(income),
        "investments": money(investments),
        "mortgage_principal": money(principal),
        "wealth_total": money(wealth_total),
        "spending_total": money(spending_total),
        "spending_categories": category_rows,
        "unallocated": money(unallocated),
        "total_outflows": money(wealth_total + spending_total),
        "caveats": caveats,
        # Kept for diagnostics/tests; not part of the rendered flow.
        "raw_spending": money(raw_spending),
        "mortgage_principal_deducted": money(applied),
    }


def calculate_income_allocation(
    db: Session,
    household_id,
    *,
    start_date: date,
    end_date: date,
) -> dict:
    """Income allocation for each month and year overlapping the range."""
    if start_date > end_date:
        start_date, end_date = end_date, start_date

    included, excluded = scope_accounts(db, household_id)
    categories = _category_names(db, household_id)
    investment_accounts = _investment_accounts(included)
    investment_ids = [account.id for account in investment_accounts]
    mortgage_accounts = _mortgage_accounts(db, household_id, included)
    today = today_utc()
    data_start = db.scalar(
        select(func.min(Transaction.posted_date)).where(
            Transaction.household_id == household_id,
            Transaction.status == "posted",
        )
    )

    months: list[dict] = []
    for month in _month_starts(start_date, end_date):
        first, last = _month_bounds(month)
        period_start = max(start_date, first)
        period_end = min(end_date, last)
        if period_start > period_end:
            continue
        months.append(
            _allocation_for_period(
                db,
                household_id,
                included,
                categories,
                investment_ids,
                mortgage_accounts,
                start=period_start,
                end=period_end,
                period=month_key(period_start),
                label=period_start.strftime("%b %Y"),
                is_partial=period_start != first
                or period_end != last
                or period_end >= today,
            )
        )

    years: list[dict] = []
    for year in range(start_date.year, end_date.year + 1):
        first, last = date(year, 1, 1), date(year, 12, 31)
        period_start = max(start_date, first)
        period_end = min(end_date, last)
        years.append(
            _allocation_for_period(
                db,
                household_id,
                included,
                categories,
                investment_ids,
                mortgage_accounts,
                start=period_start,
                end=period_end,
                period=str(year),
                label=str(year),
                is_partial=period_start != first
                or period_end != last
                or period_end >= today
                or (data_start is not None and period_start < data_start),
            )
        )

    caveats: list[str] = []
    if investment_accounts:
        caveats.append(
            "Investment contributions count net transfers into investment accounts. Buys funded by "
            "cash already inside an investment account are not new contributions."
        )
    else:
        caveats.append(
            "No investment accounts are included, so investment contributions are not shown."
        )
    if any(period["is_partial"] for period in months + years):
        caveats.append(
            "Periods clipped to the selected range, periods still in progress, and years "
            "that begin before recorded transaction history are marked partial."
        )
    if not any(period["income"] > 0 for period in months + years):
        caveats.append("No positive income was recorded in the selected range.")
    caveats = list(dict.fromkeys(caveats))

    methodology = [
        "Income is the sum of positive, posted, non-transfer transactions in included accounts.",
        "Wealth building is net transfers into investment accounts plus the reduction in mortgage "
        "balances (principal repaid).",
        "Spending is posted, non-transfer expenses, less any mortgage principal that was included "
        "in a Housing/Mortgage/Loan category.",
        "Transfers between your own accounts are neither income nor spending; they are handled as "
        "wealth building when they land in an investment or mortgage account.",
        "Money that is neither spent nor moved to wealth remains in cash and is shown as "
        "'Cash retained'.",
    ]

    result = AnalyticResult(
        name="income_allocation",
        inputs={"start_date": start_date, "end_date": end_date},
        date_range={"start": start_date, "end": end_date},
        included_accounts=[account_dict(account) for account in included],
        excluded_accounts=excluded,
        metrics={"months": months, "years": years},
        caveats=caveats,
        methodology=methodology,
    )
    return result.as_dict()
