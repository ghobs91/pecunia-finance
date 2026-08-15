"""Deterministic analytics: shared result envelope and helpers.

Every analytic result carries:
  - inputs: the parameters it was called with
  - date_range: the effective range evaluated
  - included_accounts / excluded_accounts: account coverage
  - metrics: calculated values
  - caveats: data limitations
  - methodology: human-readable description of the calculation

These functions are the ONLY source of computed financial numbers in the
system. The LLM layer reads from them and never computes values itself.
"""

from __future__ import annotations

import calendar
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.logging_conf import get_logger
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household

log = get_logger("pecunia.analytics")


class AnalyticsError(ValueError):
    """Raised when an analytic cannot be computed from available data."""


@dataclass
class AnalyticResult:
    name: str
    inputs: dict[str, Any]
    date_range: dict[str, str | None]
    included_accounts: list[dict] = field(default_factory=list)
    excluded_accounts: list[dict] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    caveats: list[str] = field(default_factory=list)
    methodology: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "inputs": self.inputs,
            "date_range": self.date_range,
            "included_accounts": self.included_accounts,
            "excluded_accounts": self.excluded_accounts,
            "metrics": self.metrics,
            "caveats": self.caveats,
            "methodology": self.methodology,
        }


def account_dict(a: FinancialAccount) -> dict:
    return {"id": str(a.id), "name": a.name, "type": a.type, "is_liability": a.is_liability}


def scope_accounts(
    db: Session,
    household_id,
    *,
    account_types: Sequence[str] | None = None,
    include_closed: bool = False,
    include_excluded: bool = False,
) -> tuple[list[FinancialAccount], list[FinancialAccount]]:
    """Return (included, excluded) accounts for a household.

    Exclusions: inactive/closed accounts, and accounts flagged
    exclude_from_reports (unless include_excluded). account_types filters
    the included set but excluded accounts still get reported as excluded.
    """
    stmt = select(FinancialAccount).where(FinancialAccount.household_id == household_id)
    accounts = list(db.scalars(stmt).all())

    included, excluded = [], []
    for a in accounts:
        reasons = []
        if not a.is_active or (a.closed_at is not None and not include_closed):
            reasons.append("inactive_or_closed")
        if a.exclude_from_reports and not include_excluded:
            reasons.append("exclude_from_reports")
        if account_types is not None and a.type not in account_types:
            reasons.append("type_not_requested")
        if reasons:
            excluded.append({**account_dict(a), "exclusion_reason": ",".join(reasons)})
        else:
            included.append(a)
    return included, excluded


def latest_snapshot_for_accounts(
    db: Session, account_ids: Sequence, as_of: date
) -> dict[str, float | None]:
    """Latest snapshot balance <= as_of per account. {account_id: balance}."""
    result: dict[str, float | None] = {}
    if not account_ids:
        return result
    rows = db.execute(
        select(
            AccountBalanceSnapshot.account_id,
            AccountBalanceSnapshot.balance,
            AccountBalanceSnapshot.as_of_date,
        )
        .where(
            AccountBalanceSnapshot.account_id.in_(account_ids),
            AccountBalanceSnapshot.as_of_date <= as_of,
        )
        .order_by(AccountBalanceSnapshot.account_id, AccountBalanceSnapshot.as_of_date.desc())
    ).all()
    for account_id, balance, _snap_date in rows:
        result.setdefault(str(account_id), float(balance))
    return result


def today_utc() -> date:
    return datetime.now(UTC).date()


def is_complete_month(start: date, end: date) -> bool:
    """True when [start, end] exactly covers one or more whole calendar months."""
    if start.day != 1:
        return False
    last = calendar.monthrange(end.year, end.month)[1]
    return end.day == last and start <= end


def previous_period(start: date, end: date, *, months: int = 1) -> tuple[date, date]:
    """Shift a period back by N months with day clamping (used for MoM)."""
    prev_start = start - relativedelta(months=months)
    prev_end = end - relativedelta(months=months)
    return prev_start, prev_end


def previous_year_period(start: date, end: date) -> tuple[date, date]:
    """Shift a period back by one year with day clamping (used for YoY)."""
    return start - relativedelta(years=1), end - relativedelta(years=1)


def month_key(d: date) -> str:
    return d.strftime("%Y-%m")


def days_in_period(start: date, end: date) -> int:
    return max((end - start).days + 1, 1)


def safe_div(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def money(value: float | None, digits: int = 2) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def ensure_household(db: Session, household_id) -> Household:
    hh = db.get(Household, household_id)
    if hh is None:
        raise AnalyticsError(f"Household {household_id} not found")
    return hh
