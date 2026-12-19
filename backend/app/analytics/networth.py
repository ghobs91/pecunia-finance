"""Net-worth calculations. Sign convention: assets positive, liabilities negative."""

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.assets import (
    STALE_VALUATION_DAYS,
    PropertyValueIndex,
    missing_property_caveat,
)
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

    index = PropertyValueIndex.load(db, household_id)
    positions = index.at(as_of, allow_current_balance=True)
    property_value = positions["property_value"]
    property_equity = positions["property_equity"]
    if positions["property_count"] and positions["valued_property_count"] < positions["property_count"]:
        caveats.append(
            "Some properties have no market value yet and are excluded from net worth. "
            "Configure Bridge in Settings → Property or enter a value manually."
        )
    unlinked = [
        position
        for position in positions["positions"]
        if position.market_value is not None and not position.mortgage_linked
    ]
    if unlinked:
        names = ", ".join(position.name for position in unlinked)
        caveats.append(
            f"No mortgage is linked for: {names}. Full market value is counted as an asset "
            "while any related loan account still counts as a liability, which double-counts "
            "the debt until the mortgage is linked."
        )
    stale = [
        position
        for position in positions["positions"]
        if position.market_value is not None
        and position.as_of is not None
        and position.as_of < as_of - timedelta(days=STALE_VALUATION_DAYS)
    ]
    if stale:
        names = ", ".join(position.name for position in stale)
        caveats.append(f"Market values for {names} are older than {STALE_VALUATION_DAYS} days; refresh them.")

    account_assets = sum(c["balance"] for c in covered if c["balance"] > 0)
    account_liabilities = sum(c["balance"] for c in covered if c["balance"] < 0)

    missing_property = missing_property_caveat(covered, positions)
    if missing_property:
        caveats.append(missing_property)

    return AnalyticResult(
        name="calculate_net_worth",
        inputs={"as_of_date": as_of.isoformat()},
        date_range={"start": None, "end": as_of.isoformat()},
        included_accounts=covered,
        excluded_accounts=excluded,
        metrics={
            "net_worth": money(total + property_value),
            "assets": money(account_assets + property_value),
            "liabilities": money(account_liabilities),
            "account_count": len(covered),
            "unknown_balance_account_count": len(uncovered),
            "property_value": property_value,
            "property_equity": property_equity,
            "mortgage_balance": positions["mortgage_balance"],
            "property_count": positions["property_count"],
            "valued_property_count": positions["valued_property_count"],
        },
        caveats=caveats,
        methodology=(
            "Net worth is the sum of the most recent balance snapshot on or before the "
            "as-of date for each active, report-included account, plus the market value of "
            "each property. Asset balances are positive; liability balances (credit cards, "
            "loans, mortgages) are negative. A linked mortgage is therefore subtracted from "
            "the property's market value once, through the account balance. Accounts without "
            "any balance data are excluded and reported as caveats."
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

    index = PropertyValueIndex.load(db, household_id)

    series = []
    for p in points:
        total = 0.0
        positive = negative = 0.0
        known = 0
        for a in included:
            entries = by_account.get(str(a.id), [])
            vals = [bal for d, bal in entries if d <= p]
            if vals:
                total += vals[-1]
                if vals[-1] > 0:
                    positive += vals[-1]
                else:
                    negative += vals[-1]
                known += 1
        property_values = index.at(p, allow_current_balance=True)
        series.append(
            {
                "date": p.isoformat(),
                "net_worth": money(total + property_values["property_value"]),
                "assets": money(positive + property_values["property_value"]),
                "liabilities": money(negative),
                "total_assets": money(positive + property_values["property_equity"]),
                "property_value": property_values["property_value"],
                "property_equity": property_values["property_equity"],
                "mortgage_balance": property_values["mortgage_balance"],
                "covered_accounts": known,
                "total_accounts": len(included),
                "covered_properties": property_values["valued_property_count"],
                "total_properties": property_values["property_count"],
                "coverage_fraction": money(safe_div(known, len(included)), 4) if included else None,
            }
        )

    full_coverage = all(s["covered_accounts"] == s["total_accounts"] and s["total_accounts"] > 0 for s in series)
    caveats = []
    if not full_coverage:
        caveats.append(
            "Historical net worth before the first balance snapshot of each account is "
            "unknown; uncovered accounts are omitted from each point. Snapshots are only "
            "recorded when a connector syncs, someone posts one, or the snapshot job and "
            "backfill derive them from transactions."
        )
    if any(s["total_accounts"] == 0 for s in series):
        caveats.append("No report-included accounts were found; the series is empty.")
    if any(s["total_properties"] and s["covered_properties"] < s["total_properties"] for s in series):
        caveats.append(
            "Properties without a market value dated on or before a point are omitted from "
            "that point (their value is never backfilled)."
        )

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
            "positive, liabilities negative), plus the most recent property market value "
            "dated on or before that point. total_assets is positive account balances plus "
            "property equity (value minus linked mortgage); net_worth additionally subtracts "
            "unlinked liabilities. Snapshots come from connector syncs, manual entries, or "
            "the daily/backfill snapshot job; the series is never interpolated between "
            "snapshots, and accounts without data at a point are excluded from that point "
            "and tracked in coverage_fraction."
        ),
    ).as_dict()
