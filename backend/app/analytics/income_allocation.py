"""Where income goes: investing, spending, and saving, by month and year.

The allocation is deliberately deterministic and uses the same account
scope and transaction conventions as the rest of the analytics package:

* income = positive, posted, non-transfer transactions in included non-mortgage
  accounts, excluding transfer-kind categories;
* investing = full mortgage payments (principal, interest, and escrow) plus new
  money moved into investment, retirement, and education savings accounts;
* spending = posted ordinary expenses, excluding mortgage payments and
  transfers;
* saving = income left in checking/savings after investing and spending.

When outflows exceed income, the difference is funded from existing cash and
shown as ``cash_reserves_used`` rather than negative saving.
"""

from __future__ import annotations

import calendar
import re
import uuid
from collections import defaultdict
from datetime import date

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
from app.analytics.spending import (
    _category_names,
    _effective_splits,
    _expense_query,
    _merchant_names,
)
from app.models.accounts import FinancialAccount
from app.models.enums import INVESTMENT_ACCOUNT_TYPES
from app.models.investments import InvestmentTransaction
from app.models.properties import Property
from app.models.transactions import Category, Transaction, TransactionSplit
from app.services.card_payments import (
    card_coverage_note,
    format_amount,
    uncovered_card_payments,
)

# A payment recorded on both the checking and mortgage sides lands within a
# few days of itself; matching by amount inside this window avoids counting
# the same movement twice.
TRANSFER_MATCH_DAYS = 5

# Old expense categories that may contain a mortgage payment. The migration
# moves these rows to the Mortgage transfer category; this pattern keeps
# uncategorized/legacy imports classifiable while matching a mortgage-side
# transfer to its cash leg.
HOUSING_PATTERN = re.compile(r"mortgage|housing|loan|debt", re.IGNORECASE)

INVESTMENT_INFLOW_TYPES = ("contribution", "transfer_in")
INVESTMENT_OUTFLOW_TYPES = ("withdrawal", "transfer_out")

# A mortgage servicer's escrow-interest row is internal servicing, not a new
# household payment; counting it as investing would inflate the division.
ESCROW_INTEREST_PATTERN = re.compile(
    r"(interest\s+on\s+escrow|escrow\s+interest)", re.IGNORECASE
)

# Positive retirement-account rows that are investment income/growth or internal
# movements, not new payroll contributions.
RETIREMENT_INCOME_PATTERN = re.compile(
    r"\b(dividend|dividends|interest|sale|sold|distribution|rollover|fee|fees|tax|taxes|"
    r"refund|reimburse|reversal|transfer)\b",
    re.IGNORECASE,
)

# Cash-side education contributions often appear only as a checking outflow
# naming the plan because the 529 provider is not connected.
EDUCATION_CASH_PATTERN = re.compile(
    r"(529|college\s+(savings|fund)|coverdell|education\s+savings)", re.IGNORECASE
)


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
    db: Session,
    household_id,
    account_ids: list[uuid.UUID],
    start: date,
    end: date,
) -> float:
    """Positive posted non-transfer income, excluding transfer-kind categories."""
    if not account_ids:
        return 0.0
    total = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0))
        .select_from(Transaction)
        .outerjoin(Category, Category.id == Transaction.category_id)
        .where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.amount > 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.account_id.in_(account_ids),
            (Transaction.category_id.is_(None)) | (Category.kind != "transfer"),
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
    *,
    exclude_transaction_ids: set[uuid.UUID] | None = None,
) -> tuple[dict[str, float], dict[str, bool]]:
    """Unsigned expense totals keyed by category name, merging duplicates.

    Also returns which names are essential. If duplicate names disagree, any
    essential category keeps the merged name essential.
    """
    if not account_ids:
        return {}, {}
    txns = _expense_query(db, household_id, start, end, account_ids)
    if exclude_transaction_ids:
        txns = [txn for txn in txns if txn.id not in exclude_transaction_ids]
    if not txns:
        return {}, {}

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
    essential_by_name: dict[str, bool] = {}
    for category_id, total in totals_by_id.items():
        meta = categories.get(category_id, {})
        name = meta.get("name") or "Uncategorized"
        totals_by_name[name] += total
        is_essential = bool(meta.get("is_essential", False))
        essential_by_name[name] = essential_by_name.get(name, False) or is_essential
    return dict(totals_by_name), essential_by_name


def _investment_accounts(included: list[FinancialAccount]) -> list[FinancialAccount]:
    return [account for account in included if account.type in INVESTMENT_ACCOUNT_TYPES]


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


def _mortgage_payment_breakdown(
    db: Session,
    mortgage_accounts: list[FinancialAccount],
    cash_account_ids: list[uuid.UUID],
    categories: dict[str, dict],
    *,
    start: date,
    end: date,
) -> tuple[float, set[uuid.UUID], set[uuid.UUID]]:
    """Full mortgage payments, claimed cash ids, and one visible leg per payment."""
    mortgage_ids = [account.id for account in mortgage_accounts]
    mortgage_category_ids = {
        category_id
        for category_id, info in categories.items()
        if (info.get("name") or "").strip().lower() == "mortgage"
    }

    cash_rows: list = []
    if cash_account_ids:
        cash_rows = db.execute(
            select(
                Transaction.id,
                Transaction.posted_date,
                Transaction.amount,
                Transaction.category_id,
                Category.name,
                Category.kind,
            )
            .select_from(Transaction)
            .outerjoin(Category, Category.id == Transaction.category_id)
            .where(
                Transaction.account_id.in_(cash_account_ids),
                Transaction.posted_date >= start,
                Transaction.posted_date <= end,
                Transaction.amount < 0,
                Transaction.status == "posted",
            )
        ).all()

    transfer_rows = db.execute(
        select(
            Transaction.id,
            Transaction.posted_date,
            Transaction.amount,
            Transaction.payee,
            Transaction.original_description,
        ).where(
            Transaction.account_id.in_(mortgage_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.is_transfer.is_(True),
            Transaction.status == "posted",
            Transaction.amount > 0,
        )
    ).all()

    claimed_cash_ids: set[uuid.UUID] = set()
    payment_ids: set[uuid.UUID] = set()
    total = 0.0
    for txn_id, transfer_day, transfer_amount, payee, original_description in transfer_rows:
        amount = float(transfer_amount or 0)
        if amount <= 0.005:
            continue
        text = f"{payee or ''} {original_description or ''}"
        if ESCROW_INTEREST_PATTERN.search(text):
            continue

        match_id: uuid.UUID | None = None
        for cash_id, cash_day, cash_amount, category_id, category_name, category_kind in cash_rows:
            if cash_id in claimed_cash_ids:
                continue
            if abs(abs(float(cash_amount or 0)) - amount) > 0.005:
                continue
            if abs((cash_day - transfer_day).days) > TRANSFER_MATCH_DAYS:
                continue
            # Only treat an ambiguous cash row as the mortgage leg when its
            # category is empty, a transfer, or old housing/loan-like.
            is_candidate = (
                str(category_id) in mortgage_category_ids
                or category_id is None
                or category_kind == "transfer"
                or bool(HOUSING_PATTERN.search(category_name or ""))
            )
            if not is_candidate:
                continue
            match_id = cash_id
            break

        if match_id is not None:
            claimed_cash_ids.add(match_id)
            payment_ids.add(match_id)
            total += amount
        else:
            # Mortgage-side transfer without an imported cash leg.
            payment_ids.add(txn_id)
            total += amount

    # Cash-side Mortgage rows whose mortgage account is not imported (or has
    # no transfer leg) are still full household payments. Rows already matched
    # above are excluded so a payment seen on both sides counts once.
    for cash_id, _day, amount, category_id, _name, _kind in cash_rows:
        if cash_id in claimed_cash_ids or str(category_id) not in mortgage_category_ids:
            continue
        total += abs(float(amount or 0))
        claimed_cash_ids.add(cash_id)
        payment_ids.add(cash_id)

    return total, claimed_cash_ids, payment_ids


def _mortgage_payments(
    db: Session,
    mortgage_accounts: list[FinancialAccount],
    cash_account_ids: list[uuid.UUID],
    categories: dict[str, dict],
    *,
    start: date,
    end: date,
) -> tuple[float, set[uuid.UUID]]:
    """Full mortgage payments, and the cash transaction ids already counted.

    Payments include principal, interest, and escrow. A payment can be present
    on the mortgage account as a positive transfer and on checking/credit as a
    negative row; it is counted once. A cash-side row categorized ``Mortgage``
    counts even when the mortgage account has no imported ledger.
    """
    total, claimed_cash_ids, _payment_ids = _mortgage_payment_breakdown(
        db,
        mortgage_accounts,
        cash_account_ids,
        categories,
        start=start,
        end=end,
    )
    return total, claimed_cash_ids


def _cash_side_investments(
    db: Session,
    account_ids: list[uuid.UUID],
    start: date,
    end: date,
    *,
    cash_account_ids: list[uuid.UUID],
    exclude_cash_ids: set[uuid.UUID] | None = None,
) -> float:
    """Money that went into investments from rows categorized ``Investments``.

    Imports and connectors rarely carry both legs of a contribution, so each
    row is read by the side it sits on: a cash outflow is a contribution, and
    an investment inflow without a matching cash outflow is also a
    contribution. A movement present on both sides is counted once.
    """
    if not account_ids:
        return 0.0

    cash_ids = set(cash_account_ids)
    excluded = exclude_cash_ids or set()
    stmt = (
        select(
            Transaction.id,
            Transaction.account_id,
            Transaction.posted_date,
            Transaction.amount,
        )
        .select_from(Transaction)
        .join(Category, Category.id == Transaction.category_id)
        .where(
            Transaction.account_id.in_(account_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.status == "posted",
            Category.kind == "transfer",
            func.lower(Category.name) == "investments",
        )
    )
    if excluded:
        stmt = stmt.where(Transaction.id.notin_(excluded))
    rows = db.execute(stmt).all()

    cash_out: list[list] = []  # [amount, day, matched]
    investment_in: list[tuple[float, date]] = []
    investment_out = 0.0
    for _txn_id, account_id, day, amount in rows:
        value = float(amount or 0)
        if account_id in cash_ids:
            if value < 0:
                cash_out.append([-value, day, False])
        elif value > 0:
            investment_in.append((value, day))
        else:
            investment_out += -value

    total = sum(entry[0] for entry in cash_out)
    for value, day in investment_in:
        for entry in cash_out:
            if entry[2] or abs(entry[0] - value) > 0.005:
                continue
            if abs((entry[1] - day).days) > TRANSFER_MATCH_DAYS:
                continue
            entry[2] = True
            break
        else:
            total += value

    if not investment_in:
        total += investment_out
    return total


def _education_cash_contributions(
    db: Session,
    cash_account_ids: list[uuid.UUID],
    start: date,
    end: date,
) -> tuple[float, set[uuid.UUID]]:
    """529/college-savings contributions visible only on the cash side."""
    if not cash_account_ids:
        return 0.0, set()
    rows = db.execute(
        select(
            Transaction.id,
            Transaction.amount,
            Transaction.payee,
            Transaction.original_description,
        ).where(
            Transaction.account_id.in_(cash_account_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.amount < 0,
            Transaction.status == "posted",
        )
    ).all()
    total = 0.0
    matched_ids: set[uuid.UUID] = set()
    for txn_id, amount, payee, original_description in rows:
        text = f"{payee or ''} {original_description or ''}"
        if not EDUCATION_CASH_PATTERN.search(text):
            continue
        total += abs(float(amount or 0))
        matched_ids.add(txn_id)
    return total, matched_ids


def _retirement_payroll_contributions(
    db: Session,
    retirement_account_ids: list[uuid.UUID],
    categories: dict[str, dict],
    *,
    start: date,
    end: date,
    exclude_account_ids: set[uuid.UUID],
    allow_investment_category: bool,
) -> float:
    """Positive payroll purchases inside retirement accounts (e.g. 401(k))."""
    eligible = [account_id for account_id in retirement_account_ids if account_id not in exclude_account_ids]
    if not eligible:
        return 0.0
    rows = db.execute(
        select(
            Transaction.amount,
            Transaction.category_id,
            Transaction.payee,
            Transaction.original_description,
        ).where(
            Transaction.account_id.in_(eligible),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.status == "posted",
            Transaction.amount > 0,
            Transaction.is_transfer.is_(False),
        )
    ).all()
    total = 0.0
    for amount, category_id, payee, original_description in rows:
        info = categories.get(str(category_id)) if category_id else None
        category_name = ((info or {}).get("name") or "").strip().lower()
        category_kind = (info or {}).get("kind")
        if category_kind == "income":
            continue
        # Without a ledger transfer the generic cash-side path already reads
        # Investment-category investment rows; with a ledger it does not run.
        if category_name == "investments" and not allow_investment_category:
            continue
        text = f"{payee or ''} {original_description or ''}"
        if RETIREMENT_INCOME_PATTERN.search(text):
            continue
        total += float(amount or 0)
    return total


def _investment_contribution_transaction_ids(
    db: Session,
    household_id,
    investment_accounts: list[FinancialAccount],
    start: date,
    end: date,
    *,
    cash_account_ids: list[uuid.UUID],
    categories: dict[str, dict],
) -> tuple[set[uuid.UUID], str | None]:
    """Transaction rows behind the investment-contribution segment.

    InvestmentTransaction rows are not ledger transactions, so they cannot be
    shown in the transaction table; callers receive a caveat when they exist.
    """
    if not investment_accounts:
        rows = db.scalars(
            select(Transaction.id)
            .select_from(Transaction)
            .join(Category, Category.id == Transaction.category_id)
            .where(
                Transaction.household_id == household_id,
                Transaction.account_id.in_(cash_account_ids),
                Transaction.posted_date >= start,
                Transaction.posted_date <= end,
                Transaction.status == "posted",
                Category.kind == "transfer",
                func.lower(Category.name) == "investments",
            )
        ).all()
        return set(rows), None

    ids: set[uuid.UUID] = set()
    investment_ids = [account.id for account in investment_accounts]
    education_ids = {
        account.id for account in investment_accounts if account.type == "education_savings"
    }
    retirement_ids = {
        account.id for account in investment_accounts if account.type == "retirement"
    }

    ledger_rows = db.execute(
        select(Transaction.id, Transaction.account_id).where(
            Transaction.household_id == household_id,
            Transaction.account_id.in_(investment_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.is_transfer.is_(True),
            Transaction.status == "posted",
        )
    ).all()
    ids.update(txn_id for txn_id, _account_id in ledger_rows)
    accounts_with_ledger = {account_id for _txn_id, account_id in ledger_rows}

    explicit_candidates = [
        account_id for account_id in investment_ids if account_id not in accounts_with_ledger
    ]
    accounts_with_explicit: set[uuid.UUID] = set()
    if explicit_candidates:
        rows = db.scalars(
            select(InvestmentTransaction.account_id).where(
                InvestmentTransaction.account_id.in_(explicit_candidates),
                InvestmentTransaction.trade_date >= start,
                InvestmentTransaction.trade_date <= end,
                InvestmentTransaction.type.in_(
                    INVESTMENT_INFLOW_TYPES + INVESTMENT_OUTFLOW_TYPES
                ),
            )
        ).all()
        accounts_with_explicit.update(rows)

    covered_accounts = accounts_with_ledger | accounts_with_explicit
    allow_investment_category = bool(accounts_with_ledger or accounts_with_explicit)

    eligible_retirement = sorted(retirement_ids - accounts_with_explicit)
    if eligible_retirement:
        rows = db.execute(
            select(
                Transaction.id,
                Transaction.category_id,
                Transaction.payee,
                Transaction.original_description,
            ).where(
                Transaction.household_id == household_id,
                Transaction.account_id.in_(eligible_retirement),
                Transaction.posted_date >= start,
                Transaction.posted_date <= end,
                Transaction.status == "posted",
                Transaction.amount > 0,
                Transaction.is_transfer.is_(False),
            )
        ).all()
        for txn_id, category_id, payee, original_description in rows:
            info = categories.get(str(category_id)) if category_id else None
            category_name = ((info or {}).get("name") or "").strip().lower()
            if (info or {}).get("kind") == "income":
                continue
            if category_name == "investments" and not allow_investment_category:
                continue
            text = f"{payee or ''} {original_description or ''}"
            if RETIREMENT_INCOME_PATTERN.search(text):
                continue
            ids.add(txn_id)

    # Cash-side education contributions only when no education account has
    # ledger/explicit evidence.
    if education_ids and not (education_ids & covered_accounts):
        _edu_total, edu_ids = _education_cash_contributions(
            db, cash_account_ids, start, end
        )
        ids.update(edu_ids)

    # Generic cash-side Investments rows are used when no investment account
    # has ledger or explicit rows.
    if not allow_investment_category:
        ids.update(
            db.scalars(
                select(Transaction.id)
                .select_from(Transaction)
                .join(Category, Category.id == Transaction.category_id)
                .where(
                    Transaction.household_id == household_id,
                    Transaction.account_id.in_(investment_ids + list(cash_account_ids)),
                    Transaction.posted_date >= start,
                    Transaction.posted_date <= end,
                    Transaction.status == "posted",
                    Category.kind == "transfer",
                    func.lower(Category.name) == "investments",
                )
            ).all()
        )

    caveat = None
    if accounts_with_explicit:
        caveat = (
            "Investment account activity recorded as investment trades (buys, sells, "
            "dividends) is included in the contribution figure but is not shown in the "
            "transaction table."
        )
    return ids, caveat


def _investment_contributions(
    db: Session,
    investment_accounts: list[FinancialAccount],
    start: date,
    end: date,
    *,
    cash_account_ids: list[uuid.UUID],
    categories: dict[str, dict],
) -> float:
    """Net new money into investment, retirement, and education accounts."""
    if not investment_accounts:
        # No investment account connected: cash-side Investments rows are the
        # only evidence of investing.
        return _cash_side_investments(
            db,
            list(cash_account_ids),
            start,
            end,
            cash_account_ids=cash_account_ids,
        )

    investment_ids = [account.id for account in investment_accounts]
    education_ids = {
        account.id for account in investment_accounts if account.type == "education_savings"
    }
    retirement_ids = {
        account.id for account in investment_accounts if account.type == "retirement"
    }

    ledger_rows = db.execute(
        select(Transaction.account_id, Transaction.amount).where(
            Transaction.account_id.in_(investment_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.is_transfer.is_(True),
            Transaction.status == "posted",
        )
    ).all()
    ledger_total = sum(float(amount or 0) for _, amount in ledger_rows)
    accounts_with_ledger = {account_id for account_id, _ in ledger_rows}

    explicit_total = 0.0
    accounts_with_explicit: set[uuid.UUID] = set()
    explicit_accounts = [
        account_id for account_id in investment_ids if account_id not in accounts_with_ledger
    ]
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
            accounts_with_explicit.add(row.account_id)

    covered_accounts = accounts_with_ledger | accounts_with_explicit

    payroll_total = 0.0
    if retirement_ids:
        payroll_total = _retirement_payroll_contributions(
            db,
            sorted(retirement_ids),
            categories,
            start=start,
            end=end,
            exclude_account_ids=accounts_with_explicit,
            allow_investment_category=bool(accounts_with_ledger or accounts_with_explicit),
        )

    # Cash-side 529 contributions are used only when no education account has
    # ledger/explicit evidence; otherwise the account side is authoritative.
    education_cash_total = 0.0
    education_cash_ids: set[uuid.UUID] = set()
    if education_ids and not (education_ids & covered_accounts):
        education_cash_total, education_cash_ids = _education_cash_contributions(
            db, cash_account_ids, start, end
        )

    generic_cash_total = 0.0
    if not accounts_with_ledger and not accounts_with_explicit:
        generic_cash_total = _cash_side_investments(
            db,
            investment_ids + list(cash_account_ids),
            start,
            end,
            cash_account_ids=cash_account_ids,
            exclude_cash_ids=education_cash_ids,
        )

    return max(
        0.0,
        ledger_total
        + explicit_total
        + payroll_total
        + education_cash_total
        + generic_cash_total,
    )


def _allocation_for_period(
    db: Session,
    household_id,
    included: list[FinancialAccount],
    categories: dict[str, dict],
    investment_accounts: list[FinancialAccount],
    mortgage_accounts: list[FinancialAccount],
    *,
    start: date,
    end: date,
    period: str,
    label: str,
    is_partial: bool,
) -> dict:
    mortgage_id_set = {account.id for account in mortgage_accounts}
    income_account_ids = [
        account.id for account in included if account.id not in mortgage_id_set
    ]
    investment_id_set = {account.id for account in investment_accounts}
    cash_account_ids = [
        account.id
        for account in included
        if account.id not in investment_id_set and account.id not in mortgage_id_set
    ]

    income = _income(db, household_id, income_account_ids, start, end)

    mortgage_payments, mortgage_cash_ids = _mortgage_payments(
        db,
        mortgage_accounts,
        cash_account_ids,
        categories,
        start=start,
        end=end,
    )
    by_category, essential_by_category = _expense_totals(
        db,
        household_id,
        income_account_ids,
        start,
        end,
        categories,
        exclude_transaction_ids=mortgage_cash_ids,
    )
    spending_total = sum(by_category.values())
    spending_essential = sum(
        total for name, total in by_category.items() if essential_by_category.get(name, False)
    )
    spending_non_essential = spending_total - spending_essential

    investment_contributions = _investment_contributions(
        db,
        investment_accounts,
        start,
        end,
        cash_account_ids=cash_account_ids,
        categories=categories,
    )
    investing_total = mortgage_payments + investment_contributions
    unallocated = income - investing_total - spending_total
    saving_total = max(0.0, unallocated)
    cash_reserves_used = max(0.0, -unallocated)

    caveats: list[str] = []
    # Card payments are excluded from spending (the card's purchases are the
    # spending), so a card whose own rows are missing leaves a hole: name it
    # rather than letting spending look smaller than it is.
    excluded = uncovered_card_payments(db, household_id=household_id, start=start, end=end)
    if excluded["total"] > 0.005:
        caveats.append(
            f"{format_amount(excluded['total'])} of card payments is excluded from spending without "
            f"purchases to replace it: {card_coverage_note(excluded)}. Card payments are never "
            "spending — the purchases are — so these amounts leave the report until the card's "
            "own transactions are imported."
        )
    if not mortgage_accounts and mortgage_payments <= 0.005:
        caveats.append(
            "No mortgage account or mortgage-category payment is included, so mortgage payments "
            "are not part of investing."
        )
    if unallocated < -0.005:
        caveats.append(
            "Outflows exceeded income in this period; existing cash covered the difference."
        )

    category_rows = [
        {
            "name": name,
            "total": money(total),
            "is_essential": bool(essential_by_category.get(name, False)),
        }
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
        "investing_total": money(investing_total),
        "investment_contributions": money(investment_contributions),
        "mortgage_payments": money(mortgage_payments),
        "spending_total": money(spending_total),
        "spending_essential": money(spending_essential),
        "spending_non_essential": money(spending_non_essential),
        "spending_categories": category_rows,
        "saving_total": money(saving_total),
        "cash_reserves_used": money(cash_reserves_used),
        "unallocated": money(unallocated),
        "total_outflows": money(investing_total + spending_total),
        "caveats": caveats,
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
                investment_accounts,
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
                investment_accounts,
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
            "Investment contributions count net transfers into investment, retirement, and "
            "education savings accounts. Buys funded by cash already inside an investment "
            "account are not new contributions."
        )
    else:
        caveats.append(
            "No investment, retirement, or education savings accounts are included; "
            "contributions can only be inferred from cash-side Investments categories."
        )
    caveats.append(
        "Mortgage payments count in full as investing — principal, interest, and escrow — "
        "with no split between them."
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
        "Income is the sum of positive, posted, non-transfer transactions in included "
        "non-mortgage accounts, excluding transfer categories.",
        "Investing is full mortgage payments (principal, interest, and escrow) plus net new "
        "contributions into investment, retirement, and education savings accounts.",
        "Spending is posted, non-transfer expenses; mortgage payments and transfers are not "
        "spending. Spending is first split into essential and non-essential categories; "
        "uncategorized spending is treated as non-essential.",
        "Saving is income left in checking and savings after spending and investing.",
        "When outflows exceed income, existing cash covers the difference and is reported as "
        "'Cash reserves used'.",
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


def income_allocation_segment_transaction_ids(
    db: Session,
    household_id,
    *,
    start_date: date,
    end_date: date,
    segment: str,
    category: str | None = None,
    essential: bool | None = None,
    merchant_id: str | None = None,
    merchant_name: str | None = None,
    exclude_categories: list[str] | None = None,
) -> dict:
    """Transaction ids behind one selected Sankey segment.

    Mirrors the transaction-selection rules used by ``calculate_income_allocation``
    and ``spending_category_merchant_flows`` so the table below the chart agrees
    with the band the user clicked. Split transactions appear in every category
    whose split matches; their table amount is the full transaction amount.
    """
    if start_date > end_date:
        start_date, end_date = end_date, start_date

    included, _excluded = scope_accounts(db, household_id)
    categories = _category_names(db, household_id)
    investment_accounts = _investment_accounts(included)
    mortgage_accounts = _mortgage_accounts(db, household_id, included)
    mortgage_ids = {account.id for account in mortgage_accounts}
    investment_ids = {account.id for account in investment_accounts}
    income_account_ids = [account.id for account in included if account.id not in mortgage_ids]
    cash_account_ids = [
        account.id
        for account in included
        if account.id not in investment_ids and account.id not in mortgage_ids
    ]
    ids: set[uuid.UUID] = set()
    caveat: str | None = None

    if segment == "income":
        ids.update(
            db.scalars(
                select(Transaction.id)
                .select_from(Transaction)
                .outerjoin(Category, Category.id == Transaction.category_id)
                .where(
                    Transaction.household_id == household_id,
                    Transaction.posted_date >= start_date,
                    Transaction.posted_date <= end_date,
                    Transaction.amount > 0,
                    Transaction.is_transfer.is_(False),
                    Transaction.status == "posted",
                    Transaction.account_id.in_(income_account_ids),
                    (Transaction.category_id.is_(None)) | (Category.kind != "transfer"),
                )
            ).all()
        )

    elif segment in ("investing", "investment_contributions", "mortgage_payments"):
        if segment in ("investing", "mortgage_payments"):
            _total, _claimed, payment_ids = _mortgage_payment_breakdown(
                db,
                mortgage_accounts,
                cash_account_ids,
                categories,
                start=start_date,
                end=end_date,
            )
            ids.update(payment_ids)
        if segment in ("investing", "investment_contributions"):
            contribution_ids, contrib_caveat = _investment_contribution_transaction_ids(
                db,
                household_id,
                investment_accounts,
                start_date,
                end_date,
                cash_account_ids=cash_account_ids,
                categories=categories,
            )
            ids.update(contribution_ids)
            caveat = contrib_caveat

    elif segment in (
        "spending",
        "essential",
        "non_essential",
        "category",
        "other_categories",
        "uncategorized",
    ):
        _total, mortgage_cash_ids, _payment_ids = _mortgage_payment_breakdown(
            db,
            mortgage_accounts,
            cash_account_ids,
            categories,
            start=start_date,
            end=end_date,
        )
        txns = [
            txn
            for txn in _expense_query(
                db, household_id, start_date, end_date, income_account_ids
            )
            if txn.id not in mortgage_cash_ids
        ]

        def split_matches(txn, predicate) -> bool:
            for cat_id, _amt in _effective_splits(db, txn):
                meta = categories.get(cat_id) or {}
                name = meta.get("name") or "Uncategorized"
                is_essential = bool(meta.get("is_essential", False))
                if predicate(cat_id, name, is_essential):
                    return True
            return False

        if segment == "spending":
            ids.update(txn.id for txn in txns)
        elif segment == "essential":
            ids.update(txn.id for txn in txns if split_matches(txn, lambda _id, _name, ess: ess))
        elif segment == "non_essential":
            ids.update(
                txn.id for txn in txns if split_matches(txn, lambda _id, _name, ess: not ess)
            )
        elif segment == "uncategorized":
            ids.update(
                txn.id
                for txn in txns
                if split_matches(
                    txn,
                    lambda cat_id, name, _ess: cat_id == "uncategorized" or name == "Uncategorized",
                )
            )
        elif segment == "category":
            if category:
                ids.update(
                    txn.id
                    for txn in txns
                    if split_matches(txn, lambda _id, name, _ess: name == category)
                )
        elif segment == "other_categories":
            excluded_names = set(exclude_categories or [])
            target_essential = bool(essential)
            ids.update(
                txn.id
                for txn in txns
                if split_matches(
                    txn,
                    lambda _id, name, is_ess: is_ess == target_essential
                    and name not in excluded_names,
                )
            )

    elif segment in ("merchant", "other_merchants"):
        txns = _expense_query(
            db, household_id, start_date, end_date, [account.id for account in included]
        )
        cats = categories
        mnames = _merchant_names(db, household_id)
        flows: dict[tuple[str, str], dict] = {}
        for txn in txns:
            merchant_key = (
                str(txn.merchant_id)
                if txn.merchant_id
                else f"payee:{txn.payee or 'unknown'}"
            )
            merchant_label = (
                mnames.get(str(txn.merchant_id), "Unknown merchant")
                if txn.merchant_id
                else f"{txn.payee or 'unknown'} (uncategorized payee)"
            )
            for cat_id, amt in _effective_splits(db, txn):
                cat_name = cats.get(cat_id, {}).get("name", "Uncategorized")
                if category and cat_name != category:
                    continue
                key = (cat_id, merchant_key)
                entry = flows.setdefault(
                    key,
                    {
                        "merchant_key": merchant_key,
                        "merchant_label": merchant_label,
                        "total": 0.0,
                        "txn_ids": set(),
                    },
                )
                entry["total"] -= amt
                entry["txn_ids"].add(txn.id)

        if segment == "merchant":
            for entry in flows.values():
                if merchant_id:
                    matched = entry["merchant_key"] == str(merchant_id)
                elif merchant_name:
                    matched = entry["merchant_label"] == merchant_name
                else:
                    matched = False
                if matched:
                    ids.update(entry["txn_ids"])
        else:
            by_merchant: dict[str, dict] = {}
            for entry in flows.values():
                current = by_merchant.setdefault(
                    entry["merchant_key"],
                    {"total": 0.0, "txn_ids": set()},
                )
                current["total"] += entry["total"]
                current["txn_ids"].update(entry["txn_ids"])
            ranked = sorted(by_merchant.items(), key=lambda item: item[1]["total"], reverse=True)
            top_keys = {key for key, _value in ranked[:12]}
            for key, entry in by_merchant.items():
                if key not in top_keys:
                    ids.update(entry["txn_ids"])
            caveat = (
                "The folded band contains the smaller merchants in this category; "
                "its rows exclude the 12 largest merchant flows."
            )

    elif segment == "saving":
        caveat = (
            "Saving is the residual left after spending and investing; it has no "
            "transactions of its own."
        )
    elif segment == "cash_reserves":
        caveat = (
            "Cash reserves used is the residual shortfall when outflows exceed income; "
            "it has no transactions of its own."
        )
    elif segment == "other_investing":
        caveat = (
            "Other investing is the part of investing not attributed to mortgage "
            "payments or investment contributions; it has no transactions of its own."
        )
    else:
        caveat = "No transaction mapping exists for this segment."

    return {"transaction_ids": list(ids), "caveat": caveat}
