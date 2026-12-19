"""Asset allocation, allocation drift, and investment analytics."""

from datetime import date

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
from app.models.investments import InvestmentHoldingSnapshot, InvestmentSecurity
from app.models.planning import AssetAllocationTarget


def calculate_asset_allocation(db: Session, household_id, *, as_of_date: date | None = None) -> dict:
    as_of = as_of_date or today_utc()
    included, excluded = scope_accounts(
        db, household_id, account_types=["brokerage", "retirement", "hsa", "other_asset"]
    )
    ids = [a.id for a in included]

    holdings = db.scalars(
        select(InvestmentHoldingSnapshot).where(
            InvestmentHoldingSnapshot.account_id.in_(ids),
            InvestmentHoldingSnapshot.as_of_date <= as_of,
        ).order_by(InvestmentHoldingSnapshot.account_id, InvestmentHoldingSnapshot.as_of_date.desc())
    ).all() if ids else []
    # Keep the latest snapshot per (account, security).
    latest: dict[tuple, InvestmentHoldingSnapshot] = {}
    for h in holdings:
        latest.setdefault((str(h.account_id), str(h.security_id)), h)

    securities = {
        str(s.id): s for s in db.scalars(
            select(InvestmentSecurity).where(InvestmentSecurity.household_id == household_id)
        ).all()
    }

    by_asset_class: dict[str, float] = {}
    by_security: dict[str, dict] = {}
    by_account: dict[str, float] = {}
    holdings_total: dict[str, float] = {}
    # An account counts as having holdings only when at least one holding has a
    # usable value. A snapshot row with no value must not make the whole
    # balance look like uninvested cash.
    accounts_with_holdings: set[str] = set()
    total = 0.0
    for (account_id, security_id), h in latest.items():
        value = float(h.market_value) if h.market_value is not None else (
            float(h.quantity) * float(h.price) if h.price is not None else None
        )
        if value is None:
            continue
        accounts_with_holdings.add(account_id)
        sec = securities.get(security_id)
        asset_class = sec.asset_class if sec else "other"
        by_asset_class[asset_class] = by_asset_class.get(asset_class, 0.0) + value
        by_security[security_id] = {
            "security_id": security_id,
            "name": sec.name if sec else "Unknown security",
            "ticker": sec.ticker if sec else None,
            "asset_class": asset_class,
            "market_value": money(value),
        }
        by_account[account_id] = by_account.get(account_id, 0.0) + value
        holdings_total[account_id] = holdings_total.get(account_id, 0.0) + value
        total += value

    # Cash inside investment accounts is the part of the account balance the
    # holdings do not already explain; adding the whole balance would count the
    # securities twice.
    account_balances = latest_snapshot_for_accounts(db, ids, as_of)
    uninvested = 0.0
    unclassified = 0.0
    unclassified_accounts: list[dict] = []
    for a in included:
        bal = account_balances.get(str(a.id))
        if bal is None:
            continue
        account_id = str(a.id)
        if account_id not in accounts_with_holdings:
            # No holdings were ever recorded for this account, so there is no
            # evidence the balance is cash. Labeling it cash invents a 100%
            # cash position and a large fake drift, so report the balance as
            # unclassified and let the caller say the mix is unknown.
            if float(bal) > 0.005:
                unclassified += float(bal)
                unclassified_accounts.append(
                    {"account_id": account_id, "name": a.name, "market_value": money(float(bal))}
                )
                by_account[account_id] = by_account.get(account_id, 0.0) + float(bal)
            continue
        cash = float(bal) - holdings_total.get(account_id, 0.0)
        if cash > 0.005:
            uninvested += cash
            by_account[account_id] = by_account.get(account_id, 0.0) + cash
    if uninvested > 0:
        by_asset_class["cash"] = by_asset_class.get("cash", 0.0) + uninvested
        total += uninvested
    if unclassified > 0:
        by_asset_class["unclassified"] = by_asset_class.get("unclassified", 0.0) + unclassified
        total += unclassified

    allocation = [
        {"asset_class": ac, "market_value": money(v),
         "share": money(safe_div(v, total), 4) if total else None}
        for ac, v in sorted(by_asset_class.items(), key=lambda kv: kv[1], reverse=True)
    ]

    return AnalyticResult(
        name="calculate_asset_allocation",
        inputs={"as_of_date": as_of.isoformat()},
        date_range={"start": None, "end": as_of.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "total_investable_value": money(total),
            "allocation": allocation,
            "securities": list(by_security.values()),
            "by_account": [
                {"account_id": k, "market_value": money(v)} for k, v in sorted(
                    by_account.items(), key=lambda kv: kv[1], reverse=True)
            ],
            "uninvested_cash": money(uninvested),
            "unclassified_value": money(unclassified),
            "unclassified_accounts": unclassified_accounts,
        },
        caveats=[
            "Holdings use the latest snapshot on or before the as-of date; stale "
            "snapshots understate current values.",
            "Cash is the part of an investment account's balance not explained by its "
            "holdings; whether it is actually swept into a money-market fund is not "
            "modeled, and an account whose balance is below its holdings shows no cash.",
            *(
                [
                    f"No holdings are recorded for {len(unclassified_accounts)} investment "
                    f"account(s) holding ${unclassified:,.0f}. Their balances are reported as "
                    "unclassified rather than cash because the asset mix is unknown; add "
                    "holding snapshots to include them in allocation and drift."
                ]
                if unclassified > 0
                else []
            ),
        ],
        methodology=(
            "For each account/security pair the latest holding snapshot ≤ as-of date "
            "contributes its market value (quantity × price, or stored market value), "
            "grouped by the security's asset class. Any account balance left over "
            "after its holdings is added as the 'cash' asset class, so securities are "
            "never counted twice. An account with no holdings at all is reported as "
            "'unclassified' instead of cash: the balance is known but its asset mix is not."
        ),
    ).as_dict()


def calculate_allocation_drift(db: Session, household_id, *, as_of_date: date | None = None) -> dict:
    as_of = as_of_date or today_utc()
    actual = calculate_asset_allocation(db, household_id, as_of_date=as_of)
    targets = db.scalars(
        select(AssetAllocationTarget).where(
            AssetAllocationTarget.household_id == household_id,
            AssetAllocationTarget.is_active.is_(True),
        )
    ).all()

    actual_map = {r["asset_class"]: r for r in actual["metrics"]["allocation"]}
    total = actual["metrics"]["total_investable_value"] or 0.0

    rows = []
    for t in targets:
        act = actual_map.get(t.asset_class, {"market_value": 0.0, "share": 0.0})
        target_pct = float(t.target_percent)
        actual_pct = act["share"] or 0.0
        target_value = total * target_pct
        rows.append(
            {
                "target_id": str(t.id),
                "name": t.name,
                "asset_class": t.asset_class,
                "target_percent": money(target_pct, 4),
                "actual_percent": money(actual_pct, 4),
                "actual_value": money(act["market_value"]),
                "target_value": money(target_value),
                "drift_percentage_points": money(actual_pct - target_pct, 4),
                "drift_value": money(float(act["market_value"]) - target_value),
            }
        )
    rows.sort(key=lambda r: abs(r["drift_percentage_points"] or 0), reverse=True)
    drift_beyond_5pct = [r for r in rows if abs(r["drift_percentage_points"] or 0) >= 0.05]

    return AnalyticResult(
        name="calculate_allocation_drift",
        inputs={"as_of_date": as_of.isoformat()},
        date_range={"start": None, "end": as_of.isoformat()},
        included_accounts=actual["included_accounts"],
        excluded_accounts=actual["excluded_accounts"],
        metrics={
            "drift": rows,
            "classes_beyond_5_percentage_points": [r["asset_class"] for r in drift_beyond_5pct],
            "target_coverage": money(safe_div(
                sum(r["actual_value"] for r in rows), total), 4) if total else None,
        },
        caveats=[
            *actual["caveats"],
            "Drift is measured against user-configured targets; no rebalancing advice "
            "is implied.",
        ],
        methodology=(
            "drift = actual allocation share − target share, in percentage points. "
            "target_value = target share × total investable value."
        ),
    ).as_dict()
