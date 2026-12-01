"""Daily balance snapshots derived from transaction history.

Net-worth history reads `AccountBalanceSnapshot` rows only. Historically those
rows were created by connector syncs, the seed, and a manual per-account POST
that no screen called — so a household fed by CSV imports had a blank chart.

This module reconstructs an end-of-day balance series per account by anchoring
on `FinancialAccount.current_balance` and walking backwards through posted
transactions, then writes the missing snapshots (idempotent: existing rows for
an (account, date) pair are never overwritten).
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.logging_conf import get_logger
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.transactions import Transaction

log = get_logger("pecunia.snapshots")

# Ten years is far beyond any useful history and keeps the loop bounded.
MAX_DAYS = 3650
DEFAULT_DAYS = 365
SOURCE_DERIVED = "derived"
SOURCE_JOB = "job"

# Where the "balance as of the window end" came from, best first.
ANCHOR_SNAPSHOT = "snapshot"       # newest existing snapshot on/before the end date
ANCHOR_BALANCE = "current_balance"  # the account's stored current_balance
ANCHOR_LEDGER = "ledger"          # sum of posted transactions (balance never maintained)


def _daily_deltas(
    db: Session, account_id: uuid.UUID, start: date, end: date
) -> dict[date, Decimal]:
    """Net transaction amount per posted date, inclusive."""
    rows = db.execute(
        select(Transaction.posted_date, func.sum(Transaction.amount))
        .where(
            Transaction.account_id == account_id,
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
        )
        .group_by(Transaction.posted_date)
    ).all()
    return {row[0]: Decimal(str(row[1] or 0)) for row in rows}


def _flows(db: Session, account_id: uuid.UUID, *, after: date | None, upto: date) -> Decimal:
    """Sum of posted transaction amounts in the (after, upto] window."""
    stmt = select(func.coalesce(func.sum(Transaction.amount), 0)).where(
        Transaction.account_id == account_id,
        Transaction.posted_date <= upto,
    )
    if after is not None:
        stmt = stmt.where(Transaction.posted_date > after)
    return Decimal(str(db.scalar(stmt) or 0))


def _anchor(db: Session, account: FinancialAccount, end: date) -> tuple[Decimal, str]:
    """Pick the most trustworthy balance at `end` and report where it came from.

    A stored snapshot beats everything (it is a recorded fact). Otherwise the
    account's current_balance is used — but a CSV household never has that
    number updated by the import, so an unset/zero balance falls back to the
    transaction ledger rather than silently producing a flat-zero history.
    """
    row = db.execute(
        select(AccountBalanceSnapshot.as_of_date, AccountBalanceSnapshot.balance)
        .where(
            AccountBalanceSnapshot.account_id == account.id,
            AccountBalanceSnapshot.as_of_date <= end,
        )
        .order_by(AccountBalanceSnapshot.as_of_date.desc())
        .limit(1)
    ).first()
    if row is not None:
        snap_day, snap_balance = row[0], Decimal(str(row[1]))
        return snap_balance + _flows(db, account.id, after=snap_day, upto=end), ANCHOR_SNAPSHOT

    current = account.current_balance
    if current is not None and Decimal(str(current)) != 0:
        # current_balance is "now": undo anything posted after the window end.
        return Decimal(str(current)) - _flows(db, account.id, after=end, upto=date.max), ANCHOR_BALANCE

    return _flows(db, account.id, after=None, upto=end), ANCHOR_LEDGER


def series_with_basis(
    db: Session, account: FinancialAccount, *, start: date, end: date
) -> tuple[dict[date, Decimal], str]:
    """`balance_series` plus the anchor basis that produced it."""
    if start > end:
        start, end = end, start
    running, basis = _anchor(db, account, end)
    deltas = _daily_deltas(db, account.id, start, end)

    series: dict[date, Decimal] = {}
    day = end
    while day >= start:
        series[day] = running
        running -= deltas.get(day, Decimal("0"))
        day -= timedelta(days=1)
    return series, basis


def balance_series(
    db: Session, account: FinancialAccount, *, start: date, end: date
) -> dict[date, Decimal]:
    """End-of-day balance for every date in [start, end].

    The window end is anchored on the newest recorded snapshot, else the
    account's current_balance, else the transaction ledger; everything earlier
    is derived by undoing each day's net flow.
    """
    return series_with_basis(db, account, start=start, end=end)[0]


def backfill_daily_snapshots(
    db: Session,
    household_id: uuid.UUID,
    *,
    start: date | None = None,
    end: date | None = None,
    days: int = DEFAULT_DAYS,
    account_ids: list[uuid.UUID] | None = None,
) -> dict:
    """Write missing daily snapshots for every active account in a household.

    Idempotent: dates that already have a snapshot are counted as skipped and
    left untouched, so manual/connector snapshots always win.
    """
    end = end or date.today()
    if start is None:
        window = max(1, min(int(days), MAX_DAYS))
        start = end - timedelta(days=window - 1)
    if start > end:
        start, end = end, start
    if (end - start).days > MAX_DAYS:
        start = end - timedelta(days=MAX_DAYS)

    stmt = select(FinancialAccount).where(
        FinancialAccount.household_id == household_id,
        FinancialAccount.is_active.is_(True),
    )
    if account_ids:
        stmt = stmt.where(FinancialAccount.id.in_(account_ids))
    accounts = db.scalars(stmt.order_by(FinancialAccount.created_at)).all()

    existing: set[tuple[uuid.UUID, date]] = set()
    if accounts:
        rows = db.execute(
            select(AccountBalanceSnapshot.account_id, AccountBalanceSnapshot.as_of_date).where(
                AccountBalanceSnapshot.account_id.in_([a.id for a in accounts]),
                AccountBalanceSnapshot.as_of_date >= start,
                AccountBalanceSnapshot.as_of_date <= end,
            )
        ).all()
        existing = {(row[0], row[1]) for row in rows}

    created = 0
    skipped = 0
    bases: dict[str, int] = {}
    warnings: list[str] = []
    for account in accounts:
        series, basis = series_with_basis(db, account, start=start, end=end)
        bases[basis] = bases.get(basis, 0) + 1
        if basis == ANCHOR_LEDGER:
            warnings.append(
                f"{account.name}: no recorded balance and no current balance, so history is "
                "derived from its transactions only. Set the account balance for accuracy."
            )
        for day, balance in series.items():
            if (account.id, day) in existing:
                skipped += 1
                continue
            db.add(
                AccountBalanceSnapshot(
                    account_id=account.id,
                    as_of_date=day,
                    balance=balance,
                    source=SOURCE_DERIVED,
                )
            )
            created += 1

    db.commit()
    log.info(
        "snapshots_backfilled",
        household=str(household_id),
        accounts=len(accounts),
        created=created,
        skipped=skipped,
        bases=bases,
        start=start.isoformat(),
        end=end.isoformat(),
    )
    return {
        "accounts": len(accounts),
        "created": created,
        "skipped": skipped,
        "start": start,
        "end": end,
        "bases": bases,
        "warnings": warnings,
    }


def snapshot_today(db: Session, *, today: date | None = None) -> dict:
    """Write today's snapshot for every active account of every household.

    Called by the nightly job; skips accounts that already have a row for the
    day (a connector sync or a manual snapshot beats the job).
    """
    day = today or date.today()
    accounts = db.scalars(
        select(FinancialAccount).where(FinancialAccount.is_active.is_(True))
    ).all()
    if not accounts:
        return {"accounts": 0, "created": 0, "date": day.isoformat()}

    already = set(
        db.scalars(
            select(AccountBalanceSnapshot.account_id).where(
                AccountBalanceSnapshot.account_id.in_([a.id for a in accounts]),
                AccountBalanceSnapshot.as_of_date == day,
            )
        ).all()
    )

    created = 0
    for account in accounts:
        if account.id in already:
            continue
        balance = balance_series(db, account, start=day, end=day)[day]
        db.add(
            AccountBalanceSnapshot(
                account_id=account.id,
                as_of_date=day,
                balance=balance,
                source=SOURCE_JOB,
            )
        )
        created += 1

    db.commit()
    log.info("snapshots_daily", date=day.isoformat(), accounts=len(accounts), created=created)
    return {"accounts": len(accounts), "created": created, "date": day.isoformat()}
