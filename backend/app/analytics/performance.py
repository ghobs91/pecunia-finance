"""Investment performance: cost basis, contributions vs. growth, TWR and IRR.

The point of this module is to answer "how much of my portfolio change was money I
put in, and how much was the market?" without an LLM touching a number.

Everything here is derived from three sources, in this order of trust:

1. ``investment_transaction`` rows — trades, dividends and any explicit
   contribution / withdrawal records. These give cost basis and realized gains.
2. ``account_balance_snapshot`` rows — the account value series used for
   time-weighted returns.
3. ``transaction`` rows categorized as transfers, used only for accounts that have
   no explicit contribution / withdrawal records, so a plain checking→brokerage
   transfer still counts as an external flow.
"""

from __future__ import annotations

from collections import defaultdict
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
from app.models.investments import (
    InvestmentHoldingSnapshot,
    InvestmentSecurity,
    InvestmentTransaction,
)
from app.models.transactions import Category, Transaction
from app.models.enums import INVESTMENT_ACCOUNT_TYPES

# Cash-flow types that move money into or out of the portfolio from outside.
INFLOW_TYPES = ("contribution", "transfer_in")
OUTFLOW_TYPES = ("withdrawal", "transfer_out")
# Types that are not trades but still affect value.
INCOME_TYPES = ("dividend", "interest")

TRADING_DAYS_FALLBACK = 365


def _balance_series(
    db: Session, account_ids: list, start: date, end: date
) -> dict[str, list[tuple[date, float]]]:
    """Balance snapshots per account inside [start, end], oldest first."""
    series: dict[str, list[tuple[date, float]]] = defaultdict(list)
    if not account_ids:
        return series
    rows = db.execute(
        select(
            AccountBalanceSnapshot.account_id,
            AccountBalanceSnapshot.as_of_date,
            AccountBalanceSnapshot.balance,
        )
        .where(
            AccountBalanceSnapshot.account_id.in_(account_ids),
            AccountBalanceSnapshot.as_of_date >= start,
            AccountBalanceSnapshot.as_of_date <= end,
        )
        .order_by(AccountBalanceSnapshot.as_of_date)
    ).all()
    for account_id, as_of, balance in rows:
        series[str(account_id)].append((as_of, float(balance)))
    return series


def _explicit_flows(
    db: Session, account_ids: list, start: date, end: date
) -> list[dict]:
    """Contribution / withdrawal rows recorded as investment transactions."""
    if not account_ids:
        return []
    rows = db.scalars(
        select(InvestmentTransaction)
        .where(
            InvestmentTransaction.account_id.in_(account_ids),
            InvestmentTransaction.trade_date >= start,
            InvestmentTransaction.trade_date <= end,
            InvestmentTransaction.type.in_((*INFLOW_TYPES, *OUTFLOW_TYPES)),
        )
        .order_by(InvestmentTransaction.trade_date)
    ).all()
    flows = []
    for t in rows:
        amount = float(t.amount or 0.0)
        if t.type in OUTFLOW_TYPES:
            amount = -abs(amount)
        else:
            amount = abs(amount)
        if amount == 0:
            continue
        flows.append(
            {
                "date": t.trade_date,
                "account_id": str(t.account_id),
                "amount": amount,
                "source": "investment_transaction",
            }
        )
    return flows


def _transfer_flows(
    db: Session, account_ids: list, start: date, end: date
) -> list[dict]:
    """Transfers in or out of an investment account, from the ledger.

    Only used for accounts without explicit contribution records: a plain
    checking→brokerage transfer shows up here as a positive amount on the
    investment account.
    """
    if not account_ids:
        return []
    rows = db.execute(
        select(
            Transaction.account_id,
            Transaction.posted_date,
            Transaction.amount,
        )
        .join(Category, Category.id == Transaction.category_id, isouter=True)
        .where(
            Transaction.account_id.in_(account_ids),
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Category.kind == "transfer",
        )
        .order_by(Transaction.posted_date)
    ).all()
    flows = []
    for account_id, posted, amount in rows:
        value = float(amount or 0.0)
        if value == 0:
            continue
        flows.append(
            {
                "date": posted,
                "account_id": str(account_id),
                "amount": value,
                "source": "ledger_transfer",
            }
        )
    return flows


def _external_flows(
    db: Session, account_ids: list, start: date, end: date
) -> tuple[list[dict], list[str]]:
    """External cash flows in [start, end], de-duplicated per account."""
    explicit = _explicit_flows(db, account_ids, start, end)
    accounts_with_explicit = {f["account_id"] for f in explicit}
    ledger = [
        f
        for f in _transfer_flows(db, account_ids, start, end)
        if f["account_id"] not in accounts_with_explicit
    ]
    flows = sorted([*explicit, *ledger], key=lambda f: f["date"])
    notes = []
    if ledger:
        notes.append(
            "Transfers were read from transactions categorized as transfers because "
            "those accounts have no explicit contribution/withdrawal records."
        )
    return flows, notes


def _chained_return(
    series: list[tuple[date, float]], flows: list[dict]
) -> tuple[float | None, int]:
    """Time-weighted return by chaining sub-period returns between snapshots.

    Each sub-period removes that period's net external flow from the ending
    value, so deposits do not get counted as performance.
    """
    if len(series) < 2:
        return None, 0
    by_date: dict[date, float] = defaultdict(float)
    for flow in flows:
        by_date[flow["date"]] += flow["amount"]

    growth = 1.0
    periods = 0
    for (d0, v0), (d1, v1) in zip(series, series[1:]):
        if v0 <= 0:
            continue
        contributed = sum(amount for day, amount in by_date.items() if d0 < day <= d1)
        growth *= (v1 - contributed) / v0
        periods += 1
    if periods == 0:
        return None, 0
    return growth - 1.0, periods


def _xirr(flows: list[tuple[date, float]]) -> float | None:
    """Annualized money-weighted return by bisection on the NPV curve."""
    if not flows:
        return None
    if not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    start = min(d for d, _ in flows)

    def npv(rate: float) -> float:
        if rate <= -1:
            return float("inf")
        total = 0.0
        for day, amount in flows:
            years = (day - start).days / TRADING_DAYS_FALLBACK
            total += amount / ((1.0 + rate) ** years)
        return total

    low, high = -0.9999, 10.0
    npv_low, npv_high = npv(low), npv(high)
    if npv_low * npv_high > 0:
        return None
    for _ in range(200):
        mid = (low + high) / 2
        value = npv(mid)
        if abs(value) < 1e-7:
            return mid
        if (value > 0) == (npv_low > 0):
            low, npv_low = mid, value
        else:
            high = mid
    return (low + high) / 2


def _annualize(total_return: float | None, days: int) -> float | None:
    if total_return is None or days <= 0:
        return None
    base = 1.0 + total_return
    if base <= 0:
        return None
    return base ** (365.0 / days) - 1.0


def _positions(
    db: Session, household_id, account_ids: list, start: date, end: date
) -> tuple[list[dict], dict, list[str]]:
    """Average-cost position table plus realized/income totals.

    Quantity and cost basis are *state*, so they are replayed from the first
    recorded transaction; realized gains, income and fees are *period* figures
    and only count transactions inside the window. Scoping the basis to the
    window would make a long-held position look like it cost almost nothing.
    """
    notes: list[str] = []
    state: dict[str, dict] = defaultdict(
        lambda: {
            "quantity": 0.0,
            "cost": 0.0,
            "realized": 0.0,
            "income": 0.0,
            "fees": 0.0,
            # True once a purchase records what the shares cost. Without it a
            # holding has a market value but no basis, which must not be read
            # as pure profit.
            "basis_known": False,
        }
    )
    security_ids = set()

    txns = db.scalars(
        select(InvestmentTransaction)
        .where(
            InvestmentTransaction.account_id.in_(account_ids),
            InvestmentTransaction.trade_date <= end,
        )
        .order_by(InvestmentTransaction.trade_date)
    ).all() if account_ids else []

    for t in txns:
        if t.security_id is None:
            continue
        key = str(t.security_id)
        security_ids.add(t.security_id)
        bucket = state[key]
        qty = float(t.quantity or 0.0)
        amount = float(t.amount or 0.0)
        in_window = t.trade_date >= start
        if in_window:
            bucket["fees"] += float(t.fees or 0.0)
        if t.type in ("buy", "transfer_in"):
            bucket["basis_known"] = True
            bucket["quantity"] += qty
            # Cash out is stored negative; fall back to quantity × price.
            bucket["cost"] += abs(amount) if amount else qty * float(t.price or 0.0)
        elif t.type in ("sell", "transfer_out"):
            held = bucket["quantity"]
            avg = safe_div(bucket["cost"], held)
            sold = min(qty, held) if held else qty
            cost_of_sold = (avg or 0.0) * sold
            if in_window:
                bucket["realized"] += amount - cost_of_sold
            bucket["quantity"] = held - sold
            bucket["cost"] -= cost_of_sold
        elif t.type in INCOME_TYPES:
            if in_window:
                bucket["income"] += amount
        elif t.type == "split" and qty:
            # Splits restate quantity without changing cost.
            bucket["quantity"] += qty

    securities = {
        str(s.id): s
        for s in db.scalars(
            select(InvestmentSecurity).where(InvestmentSecurity.household_id == household_id)
        ).all()
    }

    # Latest holding snapshot per security gives the ending market value. Every
    # held security counts, even one with no transactions on record (a legacy
    # position or a money-market sweep), because it still has value.
    latest: dict[str, InvestmentHoldingSnapshot] = {}
    if account_ids:
        rows = db.scalars(
            select(InvestmentHoldingSnapshot)
            .where(
                InvestmentHoldingSnapshot.account_id.in_(account_ids),
                InvestmentHoldingSnapshot.as_of_date <= end,
            )
            .order_by(InvestmentHoldingSnapshot.as_of_date.desc())
        ).all()
        for h in rows:
            latest.setdefault(str(h.security_id), h)
        for security_id in latest:
            state.setdefault(
                security_id,
                {
                    "quantity": 0.0,
                    "cost": 0.0,
                    "realized": 0.0,
                    "income": 0.0,
                    "fees": 0.0,
                    "basis_known": False,
                },
            )

    positions = []
    for security_id, bucket in state.items():
        snapshot = latest.get(security_id)
        held = float(snapshot.quantity) if snapshot is not None else bucket["quantity"]
        # Keep a row when something is still held, or when the window saw
        # activity (a fully sold position with a realized gain).
        if (
            held <= 1e-9
            and bucket["quantity"] <= 1e-9
            and bucket["realized"] == 0
            and bucket["income"] == 0
        ):
            continue
        security = securities.get(security_id)
        quantity = bucket["quantity"]
        if snapshot is not None:
            quantity = float(snapshot.quantity)
        market_value = None
        if snapshot is not None:
            market_value = float(snapshot.market_value) if snapshot.market_value is not None else (
                float(snapshot.quantity) * float(snapshot.price) if snapshot.price is not None else None
            )
        basis_known = bucket["basis_known"]
        cost_basis = bucket["cost"] if (basis_known and bucket["quantity"] > 1e-9) else 0.0
        unrealized = (
            market_value - cost_basis if market_value is not None and basis_known else None
        )
        positions.append(
            {
                "security_id": security_id,
                "name": security.name if security else "Unknown security",
                "ticker": security.ticker if security else None,
                "asset_class": security.asset_class if security else "other",
                "quantity": money(quantity, 6),
                "basis_known": basis_known,
                "cost_basis": money(cost_basis) if basis_known else None,
                "market_value": money(market_value),
                "unrealized_gain": money(unrealized),
                "unrealized_return": money(safe_div(unrealized, cost_basis), 4)
                if cost_basis
                else None,
                "realized_gain": money(bucket["realized"]),
                "income": money(bucket["income"]),
                "fees": money(bucket["fees"]),
            }
        )
    positions.sort(key=lambda p: p["market_value"] or 0, reverse=True)

    known = [p for p in positions if p["basis_known"]]
    totals = {
        "cost_basis": money(sum(p["cost_basis"] or 0.0 for p in known)),
        "market_value": money(sum(p["market_value"] or 0.0 for p in positions)),
        "unrealized_gain": money(sum(p["unrealized_gain"] or 0.0 for p in known)),
        "realized_gain": money(sum(p["realized_gain"] or 0.0 for p in positions)),
        "income": money(sum(p["income"] or 0.0 for p in positions)),
        "fees": money(sum(p["fees"] or 0.0 for p in positions)),
        "positions_without_basis": len(positions) - len(known),
    }
    if len(known) < len(positions):
        notes.append(
            "Some holdings have a market value but no recorded purchase in this window, so "
            "their cost basis is unknown and their unrealized gain is left blank instead of "
            "counting the whole value as profit."
        )
    if not txns:
        notes.append(
            "No investment transactions were recorded in this period, so cost basis, "
            "realized gains and income are empty rather than zero."
        )
    return positions, totals, notes


def calculate_investment_performance(
    db: Session,
    household_id,
    *,
    start: date | None = None,
    end: date | None = None,
) -> dict:
    """Cost basis, contributions vs. growth, and time/money-weighted returns."""
    as_of = end or today_utc()
    window_start = start or date(as_of.year - 1, as_of.month, 1)
    if window_start > as_of:
        window_start = as_of

    included, excluded = scope_accounts(
        db, household_id, account_types=sorted(INVESTMENT_ACCOUNT_TYPES)
    )
    ids = [a.id for a in included]
    series = _balance_series(db, ids, window_start, as_of)
    flows, flow_notes = _external_flows(db, ids, window_start, as_of)
    balances_now = latest_snapshot_for_accounts(db, ids, as_of)

    caveats: list[str] = []
    accounts = []
    totals = {"start_value": 0.0, "end_value": 0.0, "net_contributions": 0.0, "gain": 0.0}

    for account in included:
        key = str(account.id)
        points = series.get(key, [])
        account_flows = [f for f in flows if f["account_id"] == key]
        first_flow = min([f["date"] for f in account_flows], default=None)

        end_value = points[-1][1] if points else balances_now.get(key)
        end_date = points[-1][0] if points else as_of
        net_contributions = sum(f["amount"] for f in account_flows)

        # Opening value needs at least two snapshots in the window, or one
        # snapshot plus an earlier one to anchor on. Anything else is unknown,
        # and reported as unknown rather than guessed.
        start_value: float | None = None
        start_date = None
        if len(points) >= 2:
            start_date, start_value = points[0]
        else:
            anchor_day = points[0][0] if points else window_start
            prior = latest_snapshot_for_accounts(
                db, [account.id], anchor_day - timedelta(days=1)
            )
            start_value = prior.get(key)
            if start_value is not None:
                start_date = window_start
                caveats.append(
                    f"{account.name}: no opening snapshot inside the window, so the "
                    f"opening value is the most recent snapshot before it."
                )
            elif points:
                caveats.append(
                    f"{account.name}: only one balance snapshot falls in the window, "
                    "so no opening value or return can be derived for it."
                )
        if start_value is None and end_value is not None and net_contributions != 0:
            start_value = end_value - net_contributions
            start_date = window_start
            caveats.append(
                f"{account.name}: no opening snapshot, so the opening value was derived "
                "as ending value minus recorded contributions."
            )

        gain = None
        if start_value is not None and end_value is not None:
            gain = end_value - start_value - net_contributions

        twr, periods = _chained_return(points, account_flows)
        days = (end_date - start_date).days if start_date and end_date else 0
        accounts.append(
            {
                "account_id": key,
                "name": account.name,
                "type": account.type,
                "start_date": start_date.isoformat() if start_date else None,
                "end_date": end_date.isoformat() if end_date else None,
                "start_value": money(start_value),
                "end_value": money(end_value),
                "net_contributions": money(net_contributions),
                "gain": money(gain),
                "simple_return": money(safe_div(end_value - start_value, start_value), 4)
                if start_value and end_value is not None
                else None,
                "time_weighted_return": money(twr, 4),
                "annualized_return": money(_annualize(twr, days), 4),
                "sub_periods": periods,
                "first_recorded_flow": first_flow.isoformat() if first_flow else None,
            }
        )

        if start_value is not None and end_value is not None:
            totals["start_value"] += start_value
            totals["end_value"] += end_value
            totals["net_contributions"] += net_contributions
            totals["gain"] += gain or 0.0
            money_flows = [
                (start_date, -start_value),
                *[(f["date"], -f["amount"]) for f in account_flows],
                (end_date, end_value),
            ]
            irr = _xirr(money_flows)
            if irr is not None:
                accounts[-1]["money_weighted_return"] = money(irr, 4)

    totals["gain"] = money(totals["gain"])
    totals["start_value"] = money(totals["start_value"])
    totals["end_value"] = money(totals["end_value"])
    totals["net_contributions"] = money(totals["net_contributions"])
    totals["simple_return"] = money(
        safe_div(totals["end_value"] - totals["start_value"], totals["start_value"]), 4
    ) if totals["start_value"] else None

    # Portfolio-level chaining: aggregate account values per snapshot date.
    combined: dict[date, float] = defaultdict(float)
    for key, points in series.items():
        for day, value in points:
            combined[day] += value
    combined_series = sorted(combined.items())
    portfolio_twr, periods = _chained_return(combined_series, flows)
    # Annualize over the span the snapshots actually cover, not the requested
    # window: otherwise the headline annualized rate depends on the picker.
    span_days = (
        (combined_series[-1][0] - combined_series[0][0]).days
        if len(combined_series) >= 2
        else 0
    )
    totals["time_weighted_return"] = money(portfolio_twr, 4)
    totals["annualized_return"] = money(_annualize(portfolio_twr, span_days), 4)
    totals["sub_periods"] = periods

    portfolio_irr = None
    if totals["start_value"] and combined_series:
        # Same span as the accounts so the portfolio rate and the per-account
        # rates answer the same question.
        portfolio_irr = _xirr(
            [
                (combined_series[0][0], -totals["start_value"]),
                *[(f["date"], -f["amount"]) for f in flows],
                (combined_series[-1][0], totals["end_value"]),
            ]
        )
    totals["money_weighted_return"] = money(portfolio_irr, 4)

    positions, position_totals, position_notes = _positions(
        db, household_id, ids, window_start, as_of
    )

    if not flows:
        caveats.append(
            "No contributions or withdrawals were recorded in this window, so every "
            "change in value is treated as investment performance. If money moved in "
            "from outside without a matching transfer or contribution record, returns "
            "are overstated."
        )
    if portfolio_twr is not None and len(combined_series) < 3:
        caveats.append(
            "Only two balance snapshots fall inside the window; the time-weighted return "
            "is a single-period figure rather than a chained series."
        )
    caveats.extend(flow_notes)
    caveats.extend(position_notes)
    caveats.extend(
        [
            "Cost basis uses the average-cost method over the transactions in this "
            "window, so holdings acquired before the window start show no basis and no "
            "unrealized figure rather than an assumed zero cost.",
            "Values come from account and holding snapshots. Between snapshots nothing is "
            "interpolated, and a stale final snapshot understates current value.",
            "Multi-currency holdings are summed as if they were one currency; no FX "
            "conversion is applied.",
        ]
    )

    return AnalyticResult(
        name="calculate_investment_performance",
        inputs={"start": window_start.isoformat(), "end": as_of.isoformat()},
        date_range={"start": window_start.isoformat(), "end": as_of.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "totals": totals,
            "accounts": accounts,
            "positions": positions,
            "position_totals": position_totals,
            "flows": [
                {
                    "date": f["date"].isoformat(),
                    "account_id": f["account_id"],
                    "amount": money(f["amount"]),
                    "source": f["source"],
                }
                for f in flows
            ],
            "flow_count": len(flows),
            "snapshot_points": len(combined_series),
        },
        caveats=caveats,
        methodology=(
            "gain = ending value − opening value − net external contributions, where "
            "contributions are investment transactions typed contribution/transfer_in (or "
            "transfer-categorized ledger rows for accounts without them) minus "
            "withdrawals. The time-weighted return chains (ending − period flow) ÷ opening "
            "across consecutive balance snapshots and is annualized by calendar days. The "
            "money-weighted return solves for the discount rate that zeroes the net present "
            "value of the opening value, dated flows and ending value (XIRR, 365-day year). "
            "Cost basis accumulates buys at cash paid and releases average cost on sells, so "
            "realized gain = proceeds − released cost."
        ),
    ).as_dict()
