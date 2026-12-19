"""Total-assets analytics: cash + investments + retirement + property equity.

The overview headline is "total assets", which is deliberately *not* net worth:
property equity is (market value − linked mortgage balance), while a mortgage
that is not linked to a property stays in `other_liabilities`. That keeps a
linked mortgage from being subtracted twice.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    latest_snapshot_for_accounts,
    money,
    scope_accounts,
    today_utc,
)
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.enums import CASH_ACCOUNT_TYPES, INVESTMENT_ACCOUNT_TYPES, LIABILITY_ACCOUNT_TYPES
from app.models.properties import Property, PropertyValuation

RETIREMENT_ACCOUNT_TYPES = {"retirement"}
# `brokerage`/`hsa` are the "investments" bucket; `retirement` is reported
# separately even though it is also an investment account.
NON_RETIREMENT_INVESTMENT_TYPES = INVESTMENT_ACCOUNT_TYPES - RETIREMENT_ACCOUNT_TYPES
OTHER_ASSET_ACCOUNT_TYPES = {"other_asset"}
STALE_VALUATION_DAYS = 90


@dataclass
class PropertyPosition:
    property_id: str
    name: str
    market_value: float | None = None
    mortgage_balance: float | None = None
    equity: float | None = None
    as_of: date | None = None
    source: str | None = None
    mortgage_linked: bool = False


@dataclass
class PropertyValueIndex:
    """Pre-loads property valuations and mortgage snapshots so a history series
    does not issue two queries per property per sample point."""

    properties: list[Property] = field(default_factory=list)
    valuations: dict[str, list[tuple[date, float]]] = field(default_factory=dict)
    mortgages: dict[str, list[tuple[date, float]]] = field(default_factory=dict)

    @classmethod
    def load(cls, db: Session, household_id: uuid.UUID) -> PropertyValueIndex:
        props = list(
            db.scalars(
                select(Property)
                .where(Property.household_id == household_id)
                .options(selectinload(Property.mortgage_account))
                .order_by(Property.created_at)
            )
        )
        index = cls(properties=props)
        ids = [p.id for p in props]
        if not ids:
            return index
        rows = db.execute(
            select(
                PropertyValuation.property_id,
                PropertyValuation.as_of_date,
                PropertyValuation.market_value,
            )
            .where(PropertyValuation.property_id.in_(ids))
            .order_by(PropertyValuation.property_id, PropertyValuation.as_of_date)
        ).all()
        for pid, as_of, value in rows:
            index.valuations.setdefault(str(pid), []).append((as_of, float(value)))
        mortgage_ids = [p.mortgage_account_id for p in props if p.mortgage_account_id]
        if mortgage_ids:
            snaps = db.execute(
                select(
                    AccountBalanceSnapshot.account_id,
                    AccountBalanceSnapshot.as_of_date,
                    AccountBalanceSnapshot.balance,
                )
                .where(AccountBalanceSnapshot.account_id.in_(mortgage_ids))
                .order_by(AccountBalanceSnapshot.account_id, AccountBalanceSnapshot.as_of_date)
            ).all()
            for aid, as_of, balance in snaps:
                index.mortgages.setdefault(str(aid), []).append((as_of, abs(float(balance))))
        return index

    def at(self, as_of: date, *, allow_current_balance: bool = False) -> dict:
        value = mortgage = equity = 0.0
        valued = linked = 0
        positions: list[PropertyPosition] = []
        for prop in self.properties:
            entries = self.valuations.get(str(prop.id), [])
            known = [amount for day, amount in entries if day <= as_of]
            market_value = known[-1] if known else None
            if market_value is None and allow_current_balance and prop.market_value is not None:
                if prop.market_value_as_of is None or prop.market_value_as_of <= as_of:
                    market_value = float(prop.market_value)

            balance: float | None = None
            if prop.mortgage_account_id is not None:
                history = self.mortgages.get(str(prop.mortgage_account_id), [])
                known_balances = [amount for day, amount in history if day <= as_of]
                if known_balances:
                    balance = known_balances[-1]
                elif allow_current_balance:
                    account = prop.mortgage_account
                    if account is not None and account.current_balance is not None:
                        if as_of >= today_utc():
                            balance = abs(float(account.current_balance))

            position_equity = None
            if market_value is not None:
                position_equity = market_value - (balance or 0.0)
                equity += position_equity
                value += market_value
                valued += 1
                if balance is not None:
                    mortgage += balance
                    linked += 1

            positions.append(
                PropertyPosition(
                    property_id=str(prop.id),
                    name=prop.name,
                    market_value=money(market_value) if market_value is not None else None,
                    mortgage_balance=money(balance) if balance is not None else None,
                    equity=money(position_equity) if position_equity is not None else None,
                    as_of=prop.market_value_as_of,
                    source=prop.market_value_source,
                    mortgage_linked=prop.mortgage_account_id is not None,
                )
            )
        return {
            "property_count": len(self.properties),
            "valued_property_count": valued,
            "mortgage_linked_count": linked,
            "property_value": money(value),
            "mortgage_balance": money(mortgage),
            "property_equity": money(equity),
            "positions": positions,
        }


def _account_buckets(
    db: Session, household_id: uuid.UUID, as_of: date
) -> tuple[dict[str, float], list[dict], list[dict], list[dict], dict[str, float]]:
    included, excluded = scope_accounts(db, household_id)
    snapshots = latest_snapshot_for_accounts(db, [a.id for a in included], as_of)

    buckets = {"cash": 0.0, "investments": 0.0, "retirement": 0.0, "other_assets": 0.0}
    covered: list[dict] = []
    uncovered: list[dict] = []
    liabilities: list[dict] = []
    balances: dict[str, float] = {}

    for account in included:
        balance = snapshots.get(str(account.id))
        source = "snapshot"
        if balance is None:
            if account.current_balance is not None and as_of >= today_utc():
                balance = float(account.current_balance)
                source = "account.current_balance"
            else:
                uncovered.append(account_dict(account))
                continue
        balances[str(account.id)] = float(balance)
        entry = {**account_dict(account), "balance": money(balance), "source": source}

        if account.type in LIABILITY_ACCOUNT_TYPES:
            liabilities.append(entry)
            continue
        covered.append(entry)
        if account.type in CASH_ACCOUNT_TYPES:
            buckets["cash"] += float(balance)
        elif account.type in RETIREMENT_ACCOUNT_TYPES:
            buckets["retirement"] += float(balance)
        elif account.type in NON_RETIREMENT_INVESTMENT_TYPES:
            buckets["investments"] += float(balance)
        elif account.type in OTHER_ASSET_ACCOUNT_TYPES:
            buckets["other_assets"] += float(balance)

    return buckets, covered, uncovered, liabilities, balances


def missing_property_caveat(
    liabilities: list[dict], positions: dict, *, secured_loan_floor: float = 50_000.0
) -> str | None:
    """Say so when debt is recorded but the home backing it is not.

    A wiped or never-entered property leaves the balance sheet half-recorded:
    the mortgage is counted as a liability, the house contributes nothing, so
    assets read low by the whole market value. The totals cannot fix that
    themselves, so the caveat has to.
    """
    if positions.get("property_count"):
        return None
    secured = [
        entry
        for entry in liabilities
        if entry.get("type") == "mortgage"
        or (
            entry.get("type") == "loan"
            and float(entry.get("balance") or 0) <= -secured_loan_floor
        )
    ]
    if not secured:
        return None
    owed = sum(abs(float(entry.get("balance") or 0)) for entry in secured)
    names = ", ".join(str(entry.get("name")) for entry in secured)
    return (
        f"No property is recorded while {names} carries {money(owed):,.0f} of debt. "
        "Assets and net worth understate the home by its market value until the "
        "property is added in Settings → Property."
    )


def calculate_asset_summary(
    db: Session, household_id: uuid.UUID, *, as_of_date: date | None = None
) -> dict:
    """Total assets = cash + investments + retirement + other assets + property equity."""
    as_of = as_of_date or today_utc()
    buckets, covered, uncovered, liabilities, _balances = _account_buckets(
        db, household_id, as_of
    )

    index = PropertyValueIndex.load(db, household_id)
    positions = index.at(as_of, allow_current_balance=True)
    property_equity = positions["property_equity"]

    total_assets = (
        buckets["cash"]
        + buckets["investments"]
        + buckets["retirement"]
        + buckets["other_assets"]
        + property_equity
    )

    linked_ids = {
        str(prop.mortgage_account_id)
        for prop in index.properties
        if prop.mortgage_account_id is not None
    }
    other_liabilities = sum(
        abs(float(entry["balance"]))
        for entry in liabilities
        if str(entry["id"]) not in linked_ids
    )
    linked_mortgage_total = sum(
        abs(float(entry["balance"]))
        for entry in liabilities
        if str(entry["id"]) in linked_ids
    )

    caveats: list[str] = []
    if uncovered:
        names = ", ".join(account["name"] for account in uncovered)
        caveats.append(
            f"No balance data as of {as_of.isoformat()} for: {names}. "
            "Their value is treated as unknown and excluded from total assets."
        )
    if positions["property_count"] and positions["valued_property_count"] < positions["property_count"]:
        caveats.append(
            "Some properties have no market value yet; they contribute $0 to total assets. "
            "Add a Bridge Server Token in Settings → Property, or enter a value manually."
        )
    unlinked = [
        position
        for position in positions["positions"]
        if position.market_value is not None and not position.mortgage_linked
    ]
    if unlinked:
        names = ", ".join(position.name for position in unlinked)
        caveats.append(
            f"No mortgage is linked for: {names}. Equity is counted as the full market value, "
            "so any related loan elsewhere in Accounts is not netted out."
        )
    unknown_balance = [
        position
        for position in positions["positions"]
        if position.mortgage_linked and position.market_value is not None and position.mortgage_balance is None
    ]
    missing_property = missing_property_caveat(liabilities, positions)
    if missing_property:
        caveats.append(missing_property)
    if unknown_balance:
        names = ", ".join(position.name for position in unknown_balance)
        caveats.append(
            f"The linked mortgage balance is unknown for: {names}; equity is shown as the "
            "full market value until a balance snapshot exists."
        )
    stale = [
        position
        for position in positions["positions"]
        if position.market_value is not None and position.as_of is not None
        and position.as_of < as_of - timedelta(days=STALE_VALUATION_DAYS)
    ]
    if stale:
        names = ", ".join(position.name for position in stale)
        caveats.append(
            f"Market values for {names} are older than {STALE_VALUATION_DAYS} days; refresh them."
        )

    breakdown = [
        {"key": "cash", "label": "Cash", "value": money(buckets["cash"])},
        {"key": "investments", "label": "Investments", "value": money(buckets["investments"])},
        {"key": "retirement", "label": "Retirement", "value": money(buckets["retirement"])},
        {"key": "other_assets", "label": "Other assets", "value": money(buckets["other_assets"])},
        {"key": "property_equity", "label": "Property equity", "value": money(property_equity)},
    ]

    return AnalyticResult(
        name="calculate_asset_summary",
        inputs={"as_of_date": as_of.isoformat()},
        date_range={"start": None, "end": as_of.isoformat()},
        included_accounts=covered,
        excluded_accounts=uncovered,
        metrics={
            "total_assets": money(total_assets),
            "cash": money(buckets["cash"]),
            "investments": money(buckets["investments"]),
            "retirement": money(buckets["retirement"]),
            "other_assets": money(buckets["other_assets"]),
            "property_equity": money(property_equity),
            "property_value": positions["property_value"],
            "mortgage_balance": positions["mortgage_balance"],
            "other_liabilities": money(other_liabilities),
            "net_worth": money(total_assets - other_liabilities),
            "property_count": positions["property_count"],
            "valued_property_count": positions["valued_property_count"],
            "breakdown": breakdown,
            "properties": [
                {
                    "property_id": position.property_id,
                    "name": position.name,
                    "market_value": position.market_value,
                    "mortgage_balance": position.mortgage_balance,
                    "equity": position.equity,
                    "market_value_as_of": position.as_of,
                    "market_value_source": position.source,
                    "mortgage_linked": position.mortgage_linked,
                }
                for position in positions["positions"]
            ],
        },
        caveats=caveats,
        methodology=(
            "Total assets = cash (checking, savings, money market, CDs) + investments "
            "(brokerage, HSA) + retirement + other asset accounts + property equity. "
            "Property equity = latest market value on or before the as-of date minus the "
            "linked mortgage's balance (absolute value). Liabilities are not subtracted "
            "from total assets; a linked mortgage is only netted inside property equity, "
            "and unlinked liabilities are reported separately as other liabilities. "
            "Net worth = total assets − other liabilities."
        ),
    ).as_dict()


__all__ = [
    "PropertyPosition",
    "PropertyValueIndex",
    "STALE_VALUATION_DAYS",
    "calculate_asset_summary",
]
