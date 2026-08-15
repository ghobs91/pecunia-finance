"""Net-worth calculations. Sign convention: assets positive, liabilities negative."""

from datetime import date, timedelta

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
from app.models.accounts import AccountBalanceSnapshot

INTERVALS = {"daily": 1, "weekly": 7, "monthly": "month", "quarterly": "quarter"}


def calculate_net_worth(db: Session, household_id, *, as_of_date: date | None = None) -> dict:
    """Net worth = sum of latest known balances across all active accounts."""
    as_of = as_of_date or today_utc()
    included, excluded = scope_accounts(db, household_id)
    ids = [a.id for a in included]
    snapshots = latest_snapshot_for_accounts(db, ids, as_of)

    total = 0.0
    covered, uncovered = [], []
    for a in included:
        bal = snapshots.get(str(a.id))
        if bal is None:
            # Fall back to the account's latest known balance for "as of today".
            if a.current_balance is not None and as_of >= today_utc():
                bal = float(a.current_balance)
                covered.append({**account_dict(a), "balance": money(bal), "source": "account.current_balance"})
                total += bal
            else:
                uncovered.append(account_dict(a))
        else:
            covered.append({**account_dict(a), "balance": money(bal), "source": "snapshot"})
            total += bal

    caveats = []
    if uncovered:
        names = ", ".join(a["name"] for a in uncovered)
        caveats.append(
            f"No balance data as of {as_of.isoformat()} for: {names}. "
            "Their value is treated as unknown and excluded from the total."
        )
    if any(c["source"] == "account.current_balance" for c in covered):
        caveats.append(
            "Some accounts use their latest stored balance instead of a dated snapshot; "
            "historical accuracy before the first snapshot is not guaranteed."
        )

    return AnalyticResult(
        name="calculate_net_worth",
        inputs={"as_of_date": as_of.isoformat()},
        date_range={"start": None, "end": as_of.isoformat()},
        included_accounts=covered,
        excluded_accounts=excluded,
        metrics={
            "net_worth": money(total),
            "assets": money(sum(c["balance"] for c in covered if c["balance"] > 0)),
            "liabilities": money(sum(c["balance"] for c in covered if c["balance"] < 0)),
            "account_count": len(covered),
            "unknown_balance_account_count": len(uncovered),
        },
        caveats=caveats,
        methodology=(
            "Net worth is the sum of the most recent balance snapshot on or before the "
            "as-of date for each active, report-included account. Asset balances are "
            "positive; liability balances (credit cards, loans, mortgages) are negative. "
            "Accounts without any balance data are excluded and reported as caveats."
        ),
    ).as_dict()


def calculate_net_worth_history(
    db: Session, household_id, *, start_date: date, end_date: date, interval: str = "monthly"
) -> dict:
    """Net worth sampled at regular intervals using dated snapshots only.

    Point values only use snapshots dated <= the point. Accounts whose
    snapshot history starts later are carried as unknown before their
    first snapshot (not backfilled).
    """
    if start_date > end_date:
        start_date, end_date = end_date, start_date

    included, excluded = scope_accounts(db, household_id)
    ids = [a.id for a in included]

    # All snapshots for the period, ascending.
    snaps = db.execute(
        select(
            AccountBalanceSnapshot.account_id,
            AccountBalanceSnapshot.as_of_date,
            AccountBalanceSnapshot.balance,
        )
        .where(
            AccountBalanceSnapshot.account_id.in_(ids),
            AccountBalanceSnapshot.as_of_date <= end_date,
        )
        .order_by(AccountBalanceSnapshot.account_id, AccountBalanceSnapshot.as_of_date)
    ).all() if ids else []

    by_account: dict[str, list[tuple[date, float]]] = {}
    for aid, d, b in snaps:
        by_account.setdefault(str(aid), []).append((d, float(b)))

    # Generate sample points.
    points: list[date] = []
    step = INTERVALS.get(interval)
    if step == "month":
        import calendar as _c
        y, m = start_date.year, start_date.month
        while (y, m) <= (end_date.year, end_date.month):
            last = _c.monthrange(y, m)[1]
            points.append(date(y, m, min(end_date.day if (y, m) == (end_date.year, end_date.month) else last, last)))
            m += 1
            if m > 12:
                m, y = 1, y + 1
    elif step == "quarter":
        cur = start_date
        while cur <= end_date:
            points.append(cur)
            cur = cur + timedelta(days=90)
    else:
        cur = start_date
        days = int(step)
        while cur <= end_date:
            points.append(cur)
            cur = cur + timedelta(days=days)
    if not points or points[-1] < end_date:
        points.append(end_date)

    series = []
    for p in points:
        total = 0.0
        known = 0
        for a in included:
            entries = by_account.get(str(a.id), [])
            vals = [bal for d, bal in entries if d <= p]
            if vals:
                total += vals[-1]
                known += 1
        series.append(
            {
                "date": p.isoformat(),
                "net_worth": money(total),
                "covered_accounts": known,
                "total_accounts": len(included),
                "coverage_fraction": money(safe_div(known, len(included)), 4) if included else None,
            }
        )

    full_coverage = all(s["covered_accounts"] == s["total_accounts"] and s["total_accounts"] > 0 for s in series)
    caveats = []
    if not full_coverage:
        caveats.append(
            "Historical net worth before the first balance snapshot of each account is "
            "unknown; uncovered accounts are omitted from each point (no backfilling)."
        )
    if any(s["total_accounts"] == 0 for s in series):
        caveats.append("No report-included accounts were found; the series is empty.")

    return AnalyticResult(
        name="calculate_net_worth_history",
        inputs={"start_date": start_date.isoformat(), "end_date": end_date.isoformat(), "interval": interval},
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={"series": series, "interval": interval},
        caveats=caveats,
        methodology=(
            "Each point uses the most recent balance snapshot on or before that date for "
            "every report-included account, summed with the signed convention (assets "
            "positive, liabilities negative). No interpolation or backfilling is applied; "
            "accounts without data at a point are excluded from that point and tracked in "
            "coverage_fraction."
        ),
    ).as_dict()
