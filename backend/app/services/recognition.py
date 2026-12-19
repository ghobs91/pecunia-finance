"""Deterministic recognition of income and internal transfers.

Imported transactions arrive uncategorised unless a user rule or a merchant
default matches, and connectors never flag money moving between the household's
own accounts. Both gaps distort the income numbers:

* direct deposits (``PAYROLL ... ACH CREDIT``, ``DIRECT DEP``) land with no
  category, so anything that reports income by category shows nothing, and
* a credit-card payment, mortgage payment or brokerage contribution is visible
  as a *positive* amount on the receiving account, so it was counted as income
  even though no household money came in.

The rules here are deterministic and re-runnable. They only ever write
``category_source="system"`` categories (a user's own choice is never touched)
and only flag transfers the user has not already decided about. The flag is
reversible from the UI, and this module never clears it.

Three mechanisms, in this order:

1. **Liability credits** — a positive amount on a credit card, loan or mortgage
   account is a payment or a statement credit, never income. Refunds and
   reversals are left alone so they can still offset an expense.
2. **Matched pairs** — the same amount moving out of one household account and
   into another within a few days, with exactly one candidate on each side.
   Both legs are flagged so neither counts as income or spending.
3. **Card payments** — the checking-side leg of a credit-card payment is the
   same money as the card's purchases: flagging it as a transfer is what keeps
   "Bill Payments" out of the spending breakdown. Every recognised card payment
   is flagged (see `services.card_payments`); only the purchases on the card
   count as spending, so a card whose rows are missing leaves a reported gap
   rather than a payment pretending to be a bill.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from app.imports.csv_import import normalize_text
from app.logging_conf import get_logger
from app.models.accounts import FinancialAccount, Institution
from app.models.transactions import Category, Transaction
from app.services.card_payments import flag_card_payments
from app.services.category_hints import INVESTMENT_CATEGORY_NAME
from sqlalchemy import func, select
from sqlalchemy.orm import Session

log = get_logger("pecunia.services.recognition")

# Two transactions whose amounts differ by less than a cent are the same money.
PAIR_AMOUNT_TOLERANCE = Decimal("0.01")
# Card and loan payments take a few business days to post on both sides.
PAIR_WINDOW_DAYS = 5

# Matched against normalize_text(payee + description): lowercase, punctuation
# stripped. First match wins; the category name must be an income category.
INCOME_PATTERNS: tuple[tuple[str, str], ...] = (
    ("payroll", "Salary"),
    ("paycheck", "Salary"),
    ("salary", "Salary"),
    ("direct dep", "Salary"),
    ("dir dep", "Salary"),
    ("interest paid", "Interest & Dividends"),
    ("interest earned", "Interest & Dividends"),
    ("interest payment", "Interest & Dividends"),
    ("dividend", "Interest & Dividends"),
)

# A positive amount on a liability account is only a payment when the
# description says so. Anything else (a merchant credit, a statement credit) is
# the reversal of a purchase and must stay visible, not be silently hidden as a
# transfer — a refund still has to offset the spending it belongs to.
PAYMENT_HINTS = ("payment", "pymt", "thank you", "autopay", "e-pay", "bill pay")
REFUND_HINTS = ("refund", "return", "reversal", "chargeback", "dispute")

# Bank CSVs often classify each row. Two of those labels mean the money never
# left the household's own set of accounts: an internal transfer, and a
# securities trade into the household's brokerage. They must not count as
# spending, and when the counterpart leg has not been imported (a three-month
# connector lookback against a thirteen-month statement) the pair matcher
# cannot find it, so the bank's label is the best signal available.
#
# A credit card payment is deliberately NOT in this list: the bank's label only
# says a bill was paid, and only the card's own rows show what it bought.
# `services.card_payments` recognises those payments by name and flags them.
TRANSFER_CATEGORY_HINTS = (
    "transfers",
    "internal transfer",
    "savings",
    "securities trades",
    "mortgage",
)


def is_hinted_transfer(category_hint: str | None) -> bool:
    if not category_hint:
        return False
    return normalize_text(category_hint) in TRANSFER_CATEGORY_HINTS


def _haystack(payee: str | None, description: str | None) -> str:
    return normalize_text(f"{payee or ''} {description or ''}")


def _income_category_name(txn: Transaction) -> str | None:
    haystack = _haystack(txn.payee, txn.original_description)
    for pattern, category_name in INCOME_PATTERNS:
        if pattern in haystack:
            return category_name
    return None


def income_categories(db: Session, household_id: uuid.UUID) -> dict[str, Category]:
    """Income categories by lowercase name — only names recognition may assign."""
    rows = db.scalars(
        select(Category).where(
            Category.household_id == household_id,
            Category.kind == "income",
        )
    ).all()
    return {category.name.strip().lower(): category for category in rows}


def recognize_income(
    db: Session,
    *,
    household_id: uuid.UUID,
    transactions: list[Transaction],
    categories: dict[str, Category] | None = None,
) -> int:
    """Attach Salary / Interest categories to recognised income deposits.

    Only quoted-positive transactions that no one has categorised yet and that
    are not transfers are touched.
    """
    categories = categories if categories is not None else income_categories(db, household_id)
    if not categories:
        return 0
    categorized = 0
    for txn in transactions:
        if float(txn.amount) <= 0 or txn.is_transfer:
            continue
        if (txn.category_source or "none") != "none" or txn.category_id is not None:
            continue
        name = _income_category_name(txn)
        if name is None:
            continue
        category = categories.get(name.lower())
        if category is None:
            continue
        txn.category_id = category.id
        txn.category_source = "system"
        categorized += 1
    return categorized


def _is_liability_credit(txn: Transaction, account: FinancialAccount) -> bool:
    if not account.is_liability or float(txn.amount) <= 0:
        return False
    haystack = _haystack(txn.payee, txn.original_description)
    if any(hint in haystack for hint in REFUND_HINTS):
        return False
    return any(hint in haystack for hint in PAYMENT_HINTS)


def flag_liability_credits(
    transactions: list[Transaction], accounts: dict[uuid.UUID, FinancialAccount]
) -> int:
    """Flag payments/credits received on credit cards, loans and mortgages."""
    flagged = 0
    for txn in transactions:
        if txn.is_transfer:
            continue
        account = accounts.get(txn.account_id)
        if account is None or not _is_liability_credit(txn, account):
            continue
        txn.is_transfer = True
        flagged += 1
    return flagged


def _load_window(
    db: Session, household_id: uuid.UUID, since: date | None
) -> tuple[list[Transaction], list[Transaction]]:
    stmt = select(Transaction).where(
        Transaction.household_id == household_id,
        Transaction.is_transfer.is_(False),
        Transaction.status == "posted",
        Transaction.amount != 0,
    )
    if since is not None:
        stmt = stmt.where(Transaction.posted_date >= since)
    rows = list(db.scalars(stmt).all())
    return [r for r in rows if r.amount > 0], [r for r in rows if r.amount < 0]


def detect_internal_transfers(
    db: Session, *, household_id: uuid.UUID, since: date | None = None
) -> int:
    """Flag paired legs of money moving between the household's own accounts.

    A pair needs the same amount (to the cent) leaving one account and entering
    another within `PAIR_WINDOW_DAYS`, with exactly one candidate on each side.
    Ambiguous matches are left alone: a wrong transfer flag silently hides real
    income or spending, so the rule prefers to do nothing.
    """
    # Sessions run with autoflush disabled, so a flag set earlier in this call
    # must be written out before the window query or it would be re-flagged.
    db.flush()
    positives, negatives = _load_window(db, household_id, since)
    if not positives or not negatives:
        return 0

    income_candidates = {txn.id for txn in positives if _income_category_name(txn) is not None}

    by_amount: dict[Decimal, list[Transaction]] = defaultdict(list)
    for negative in negatives:
        by_amount[abs(negative.amount).quantize(PAIR_AMOUNT_TOLERANCE)].append(negative)

    positives_by_id = {positive.id: positive for positive in positives}
    positive_matches: dict[uuid.UUID, list[Transaction]] = {}
    negative_matches: dict[uuid.UUID, list[Transaction]] = defaultdict(list)
    for positive in positives:
        if positive.id in income_candidates:
            continue
        key = positive.amount.quantize(PAIR_AMOUNT_TOLERANCE)
        matches = [
            negative
            for negative in by_amount.get(key, [])
            if negative.account_id != positive.account_id
            and abs((negative.posted_date - positive.posted_date).days) <= PAIR_WINDOW_DAYS
        ]
        if not matches:
            continue
        positive_matches[positive.id] = matches
        for match in matches:
            negative_matches[match.id].append(positive)

    pairs: list[tuple[Transaction, Transaction]] = []
    for positive_id, matches in positive_matches.items():
        if len(matches) != 1:
            continue
        negative = matches[0]
        if len(negative_matches[negative.id]) != 1:
            continue
        pairs.append((positives_by_id[positive_id], negative))

    for positive, negative in pairs:
        positive.is_transfer = True
        negative.is_transfer = True
    return len(pairs)


# Categories that *mean* "this money stayed inside the household". Rows
# imported by a release that did not set the transfer flag from the bank's own
# classification are repaired from their category, which is the same evidence.
TRANSFER_CATEGORY_NAMES = ("internal transfer", INVESTMENT_CATEGORY_NAME.lower(), "mortgage")


def align_transfer_flags(db: Session, *, household_id) -> int:
    """Flag rows whose category already says "not spending".

    Older imports stored the bank's classification as a category but left
    `is_transfer` at its default, so those rows counted as expenses. The
    category is the same evidence the importer now uses, so re-deriving the
    flag is a repair, not a guess. User decisions are never touched.
    """
    rows = db.scalars(
        select(Transaction)
        .join(Transaction.category)
        .where(
            Transaction.household_id == household_id,
            Transaction.is_transfer.is_(False),
            Transaction.category_source != "user",
            func.lower(Category.name).in_(TRANSFER_CATEGORY_NAMES),
        )
    ).all()
    for txn in rows:
        txn.is_transfer = True
    if rows:
        db.flush()
        log.info("transfer_flags_aligned", flagged=len(rows))
    return len(rows)


def recognize_household(db: Session, *, household_id: uuid.UUID, since: date | None = None) -> dict:
    """Apply every recogniser to a household's transactions and report counts.

    Safe to run repeatedly: it is the same function used at import time, so a
    backfill can never disagree with the import pipeline.
    """
    stmt = select(Transaction).where(Transaction.household_id == household_id)
    if since is not None:
        stmt = stmt.where(Transaction.posted_date >= since)
    transactions = list(db.scalars(stmt).all())
    accounts = {
        account.id: account
        for account in db.scalars(
            select(FinancialAccount).where(FinancialAccount.household_id == household_id)
        ).all()
    }

    # Rows imported by an older release carry the bank's classification as a
    # category but never got the flag; repair those before anything reads them.
    aligned = align_transfer_flags(db, household_id=household_id)

    # Pairs run first: a matched pair flags both legs, including the negative
    # leg that would otherwise still be counted as spending. The liability rule
    # then only sees payments whose counter-leg was never imported.
    pairs = detect_internal_transfers(db, household_id=household_id, since=since)
    transfers = flag_liability_credits(transactions, accounts)
    institution_names = {
        institution.id: institution.name
        for institution in db.scalars(
            select(Institution).where(Institution.household_id == household_id)
        ).all()
    }
    cards = flag_card_payments(
        db,
        household_id=household_id,
        transactions=transactions,
        accounts=accounts,
        institution_names=institution_names,
    )
    db.flush()
    categories = income_categories(db, household_id)
    income = recognize_income(
        db, household_id=household_id, transactions=transactions, categories=categories
    )
    summary = {
        "transactions": len(transactions),
        "liability_credits": transfers,
        "income_categorized": income,
        "pairs_flagged": pairs,
        "flags_aligned": aligned,
        **cards,
    }
    log.info("recognition_complete", **{k: v for k, v in summary.items()})
    return summary


def recognition_window_start(oldest_imported: date | None) -> date | None:
    """Start of the pair window for a batch whose oldest row is `oldest_imported`.

    The counter-leg of a pair sits within `PAIR_WINDOW_DAYS` of its partner and
    may have been imported earlier, so the window opens before the oldest row of
    the current batch rather than at the newest one.
    """
    if oldest_imported is None:
        return None
    return oldest_imported - timedelta(days=PAIR_WINDOW_DAYS + 1)


def recognize_for_import(
    db: Session,
    *,
    household_id: uuid.UUID,
    account: FinancialAccount | None,
    oldest_imported: date | None = None,
) -> dict:
    """Recognise income and transfers right after an import batch commits.

    Runs household-wide pair detection from the oldest date in the batch so a
    payment imported on the card account pairs with its checking leg, whichever
    batch arrived first.
    """
    since = recognition_window_start(oldest_imported)
    if since is None:
        newest = db.scalar(
            select(Transaction.posted_date)
            .where(Transaction.household_id == household_id)
            .order_by(Transaction.posted_date.desc())
            .limit(1)
        )
        since = recognition_window_start(newest)
    summary = recognize_household(db, household_id=household_id, since=since)
    if account is not None and account.is_liability:
        # The pair window is tight; a liability credit must be flagged even when
        # its counter-leg is outside the window or not imported at all.
        summary["liability_credits"] += flag_liability_credits(
            list(
                db.scalars(
                    select(Transaction).where(
                        Transaction.household_id == household_id,
                        Transaction.account_id == account.id,
                        Transaction.is_transfer.is_(False),
                        Transaction.amount > 0,
                    )
                ).all()
            ),
            {account.id: account},
        )
    return summary
