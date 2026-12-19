"""Credit-card payments are not spending; the card's purchases are.

A card payment moves money from a checking account to a card the household
already owns. Nothing leaves the household at that moment — the purchases on
the card did — so counting the payment as a bill double-counts the money and
buries the real categories behind a "Bill Payments" band.

So every recognised card payment is flagged as a transfer and drops out of
spending, full stop. Only the rows the card itself recorded count as spending.

That has a consequence worth stating: when a card is not linked, or its imported
history starts after a payment, the purchases behind that payment are simply not
in the ledger, and the report cannot show them. Dropping the payment is still
the right call — it is the card's purchases that are spending, and the payment
is not — but the amount has to be *visible* rather than silently missing, which
is what :func:`uncovered_card_payments` is for: it totals the payments no card
transaction can account for, and the analytics surfaces it as a caveat and a
data-quality issue.

Categories are only reassigned when they were system-owned: a user's own
categorisation is left alone, exactly like the rest of recognition, since the
transfer flag already keeps the row out of spending.
"""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import date, timedelta

from app.imports.csv_import import normalize_text
from app.logging_conf import get_logger
from app.models.accounts import FinancialAccount, Institution
from app.models.transactions import Category, Transaction
from sqlalchemy import select
from sqlalchemy.orm import Session

log = get_logger("pecunia.services.card_payments")

# Where a flagged payment is filed once the transfer flag already keeps it out of
# every spending total: the row is a movement between the household's accounts.
TRANSFER_CATEGORY = "Internal Transfer"

# A statement cycle plus posting slack. A card payment settles a statement, so
# the charges it paid sit in the ~70 days before it.
COVERAGE_WINDOW_DAYS = 70

# How banks spell the checking-side leg of a card payment ("CHASE CREDIT CRD
# EPAY", "APPLECARD GSBANK PAYMENT", "TARGET CARD SRVC PAYMENT"). Matched against
# normalize_text(payee + description), so punctuation and case are gone. Kept
# deliberately card-specific: a utility e-payment is a bill, not a card payment.
CARD_PAYMENT_MARKERS: tuple[str, ...] = (
    "credit crd",
    "credit card",
    "creditcard",
    "crd epay",
    "cardmember",
    "card member",
    "card srvc",
    "card service",
    "card services",
    "card pymt",
    "card pmt",
    "card payment",
    "card autopay",
    "applecard",
    "apple card",
    "discover e payment",
    "amex epayment",
    "amex e payment",
    "visa payment",
    "mastercard payment",
    "chase card",
    "citi card",
    "target card",
)

# Words that appear in almost every account or card name and therefore identify
# nothing. Without this list "Rewards Credit Card" would match any payment whose
# text contains "card".
GENERIC_ISSUER_TOKENS = frozenset(
    {
        "bank",
        "banks",
        "banking",
        "card",
        "cards",
        "credit",
        "account",
        "accounts",
        "checking",
        "savings",
        "financial",
        "services",
        "service",
        "national",
        "federal",
        "first",
        "union",
        "trust",
        "visa",
        "mastercard",
        "amex",
        "american",
        "express",
        "discover",
        "platinum",
        "signature",
        "rewards",
        "reward",
        "cash",
        "preferred",
        "reserve",
        "freedom",
        "unlimited",
        "sapphire",
        "everyday",
        "secured",
        "student",
        "business",
        "personal",
        "joint",
        "demo",
        "community",
        "primary",
        "shared",
        "the",
        "and",
        "for",
    }
)


def _haystack(txn: Transaction) -> str:
    return normalize_text(f"{txn.payee or ''} {txn.original_description or ''}")


def looks_like_card_payment(haystack: str) -> bool:
    """True when the text names a credit-card payment."""
    return any(marker in haystack for marker in CARD_PAYMENT_MARKERS)


def issuer_tokens(*names: str | None) -> set[str]:
    """Distinctive words of an account/institution name (``chase``, ``citi``)."""
    tokens: set[str] = set()
    for name in names:
        normalized = normalize_text(name)
        if not normalized:
            continue
        # "American Express" is "AMEX" on the checking side.
        if "american express" in normalized:
            tokens.add("amex")
        for token in normalized.split():
            if len(token) < 4 or token.isdigit() or token in GENERIC_ISSUER_TOKENS:
                continue
            tokens.add(token)
    return tokens


def resolve_card_account(
    haystack: str, card_accounts: list[FinancialAccount], tokens: dict[uuid.UUID, set[str]]
) -> FinancialAccount | None:
    """The card a payment names, if any card's issuer appears in the text.

    Ambiguity is resolved by the longest matching token; a payment that names no
    card we hold (an Apple Card payment in a Chase-only ledger) resolves to None
    on purpose rather than being guessed onto the wrong card.
    """
    best: tuple[int, FinancialAccount] | None = None
    words = set(haystack.split())
    for account in card_accounts:
        for token in tokens.get(account.id, ()):
            if token not in words:
                continue
            if best is None or len(token) > best[0]:
                best = (len(token), account)
    return best[1] if best else None


def _card_charge_dates(
    db: Session, household_id: uuid.UUID, card_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[date]]:
    """Posted charge dates per card account, oldest first."""
    dates: dict[uuid.UUID, list[date]] = defaultdict(list)
    if not card_ids:
        return dates
    rows = db.execute(
        select(Transaction.account_id, Transaction.posted_date).where(
            Transaction.household_id == household_id,
            Transaction.account_id.in_(card_ids),
            Transaction.amount < 0,
            Transaction.status == "posted",
        )
    ).all()
    for account_id, posted_date in rows:
        dates[account_id].append(posted_date)
    for values in dates.values():
        values.sort()
    return dates


def _covers(charge_dates: list[date] | None, payment_date: date) -> bool:
    if not charge_dates:
        return False
    window_start = payment_date - timedelta(days=COVERAGE_WINDOW_DAYS)
    return any(window_start <= day <= payment_date for day in charge_dates)


def _transfer_category(db: Session, household_id: uuid.UUID) -> Category | None:
    """The household's existing "Internal Transfer" category, if it has one."""
    target = normalize_text(TRANSFER_CATEGORY)
    for category in db.scalars(
        select(Category).where(
            Category.household_id == uuid.UUID(str(household_id)),
            Category.kind == "transfer",
        )
    ):
        if normalize_text(category.name) == target:
            return category
    return None


def flag_card_payments(
    db: Session,
    *,
    household_id: uuid.UUID,
    transactions: list[Transaction],
    accounts: dict[uuid.UUID, FinancialAccount],
    institution_names: dict[uuid.UUID, str] | None = None,
) -> dict[str, int]:
    """Keep card payments out of spending: every one of them is a transfer.

    Returns how many payments were newly flagged, split into those whose card has
    charges behind them and those it cannot account for; both are zero on a
    re-run.
    """
    institution_names = institution_names or {}
    card_accounts = [account for account in accounts.values() if account.type == "credit_card"]

    tokens = {
        account.id: issuer_tokens(
            account.name, institution_names.get(account.institution_id), account.subtype
        )
        for account in card_accounts
    }
    charge_dates = _card_charge_dates(db, household_id, [account.id for account in card_accounts])
    transfer_category = _transfer_category(db, household_id)

    covered = 0
    uncovered = 0
    for txn in transactions:
        if txn.amount >= 0 or txn.is_transfer or txn.status != "posted":
            continue
        account = accounts.get(txn.account_id)
        if account is None or account.is_liability:
            continue
        haystack = _haystack(txn)
        if not looks_like_card_payment(haystack):
            continue
        card = resolve_card_account(haystack, card_accounts, tokens)
        if card is not None and _covers(charge_dates.get(card.id), txn.posted_date):
            covered += 1
        else:
            uncovered += 1
        txn.is_transfer = True
        if (txn.category_source or "none") != "user" and transfer_category is not None:
            txn.category_id = transfer_category.id
            txn.category_source = "system"

    if covered or uncovered:
        log.info(
            "card_payments_recognised",
            household_id=str(household_id),
            covered=covered,
            without_card_rows=uncovered,
        )
    return {"card_payments_flagged": covered + uncovered, "card_payments_without_rows": uncovered}


def uncovered_card_payments(
    db: Session,
    *,
    household_id: uuid.UUID,
    start: date,
    end: date,
) -> dict:
    """Card payments in ``[start, end]`` that no card transaction can account for.

    These are the payments whose purchases are missing from the ledger — an
    unlinked card, or imported history that starts after the payment. They are
    excluded from spending like every other card payment, so this is how much
    spending the report cannot see.
    """
    household_id = uuid.UUID(str(household_id))
    accounts = {
        account.id: account
        for account in db.scalars(
            select(FinancialAccount).where(FinancialAccount.household_id == household_id)
        )
    }
    card_accounts = [account for account in accounts.values() if account.type == "credit_card"]
    institutions = {
        institution.id: institution.name
        for institution in db.scalars(
            select(Institution).where(Institution.household_id == household_id)
        )
    }
    tokens = {
        account.id: issuer_tokens(
            account.name, institutions.get(account.institution_id), account.subtype
        )
        for account in card_accounts
    }
    charge_dates = _card_charge_dates(db, household_id, [account.id for account in card_accounts])

    rows = db.scalars(
        select(Transaction).where(
            Transaction.household_id == household_id,
            Transaction.amount < 0,
            Transaction.status == "posted",
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
        )
    ).all()

    groups: dict[str, dict] = {}
    total = 0.0
    count = 0
    for txn in rows:
        account = accounts.get(txn.account_id)
        if account is None or account.is_liability:
            continue
        haystack = _haystack(txn)
        if not looks_like_card_payment(haystack):
            continue
        card = resolve_card_account(haystack, card_accounts, tokens)
        if card is not None and _covers(charge_dates.get(card.id), txn.posted_date):
            continue
        label = card.name if card is not None else _payment_label(txn)
        history = charge_dates.get(card.id) if card is not None else None
        group = groups.setdefault(
            label,
            {
                "label": label,
                "linked": card is not None,
                "history_start": min(history).isoformat() if history else None,
                "total": 0.0,
                "count": 0,
            },
        )
        group["total"] = round(group["total"] + abs(float(txn.amount)), 2)
        group["count"] += 1
        total += abs(float(txn.amount))
        count += 1

    return {
        "total": round(total, 2),
        "count": count,
        "groups": sorted(groups.values(), key=lambda g: g["total"], reverse=True),
    }


# Descriptors for cards people recognise by name but whose banks spell oddly.
KNOWN_CARD_LABELS: tuple[tuple[str, str], ...] = (
    ("apple credit card", "Apple Card"),
    ("applecard", "Apple Card"),
    ("apple card", "Apple Card"),
    ("target credit card", "Target Circle Card"),
    ("target card", "Target Circle Card"),
)


def _payment_label(txn: Transaction) -> str:
    """A readable name for a payment to a card the ledger does not have."""
    text = (txn.payee or txn.original_description or "").strip()
    if not text:
        return "an unlinked card"
    lowered = normalize_text(text)
    for marker, label in KNOWN_CARD_LABELS:
        if marker in lowered:
            return label
    # "APPLECARD GSBANK PAYMENT ACH WEB-RECUR x8696" -> "APPLECARD GSBANK PAYMENT ACH"
    words = [word for word in text.split() if re.search(r"[A-Za-z]", word)]
    return " ".join(words[:4]) or text


def format_amount(value: float) -> str:
    """Money for a sentence: ``$9,040.90``, never ``9040.9``."""
    return f"${float(value):,.2f}"


def card_coverage_note(excluded: dict, *, limit: int = 2) -> str:
    """Name the cards behind excluded payments.

    ``excluded`` is what :func:`uncovered_card_payments` returns:
    "Chase Sapphire Preferred (8902) (transactions start 2026-08-27), Apple Card
    and Target Circle Card (not linked), and 2 more cards".
    """
    parts = []
    for group in excluded["groups"][:limit]:
        label = group["label"]
        if group["linked"] and group["history_start"]:
            parts.append(f"{label} (transactions start {group['history_start']})")
        elif group["linked"]:
            parts.append(f"{label} (no transactions in this period)")
        else:
            parts.append(f"{label} (not linked)")
    rest = len(excluded["groups"]) - limit
    if rest > 0:
        parts.append(f"{rest} more card{'s' if rest > 1 else ''}")
    if not parts:
        return "no card named"
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + " and " + parts[-1]
