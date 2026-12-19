"""Household profile: the facts transaction data cannot tell us.

The advisor needs an age, a retirement horizon, a risk tolerance, and (when the
ledger is incomplete) income and essential-spending overrides. This service is
the single place that merges those inputs with measured values, so the API, the
analytics, and the LLM tools all see the same numbers.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from app.analytics.base import latest_snapshot_for_accounts, scope_accounts, today_utc
from app.analytics.cashflow import calculate_cash_flow
from app.analytics.spending import calculate_essential_monthly_spend
from app.models.accounts import FinancialAccount
from app.models.planning import CashReservePolicy, HouseholdProfile
from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

RISK_TOLERANCES = ("conservative", "moderate", "aggressive")
DEFAULT_RETIREMENT_AGE = 65


class ProfileValidationError(ValueError):
    """Invalid or missing profile input."""


def get_profile(db: Session, household_id) -> HouseholdProfile | None:
    return db.scalar(select(HouseholdProfile).where(HouseholdProfile.household_id == household_id))


def upsert_profile(
    db: Session, household_id, payload: dict, *, commit: bool = True
) -> HouseholdProfile:
    profile = get_profile(db, household_id) or HouseholdProfile(household_id=household_id)
    if profile.id is None:
        db.add(profile)

    if "birth_year" in payload:
        value = payload["birth_year"]
        if value is not None and not (1900 <= int(value) <= date.today().year - 15):
            raise ProfileValidationError("birth_year must be between 1900 and 15 years ago")
        profile.birth_year = int(value) if value is not None else None
    if "partner_birth_year" in payload:
        value = payload["partner_birth_year"]
        if value is not None and not (1900 <= int(value) <= date.today().year - 15):
            raise ProfileValidationError("partner_birth_year must be between 1900 and 15 years ago")
        profile.partner_birth_year = int(value) if value is not None else None
    if "retirement_age" in payload and payload["retirement_age"] is not None:
        value = int(payload["retirement_age"])
        if not (40 <= value <= 90):
            raise ProfileValidationError("retirement_age must be between 40 and 90")
        profile.retirement_age = value
    if "risk_tolerance" in payload and payload["risk_tolerance"] is not None:
        value = str(payload["risk_tolerance"]).lower()
        if value not in RISK_TOLERANCES:
            raise ProfileValidationError(f"risk_tolerance must be one of {RISK_TOLERANCES}")
        profile.risk_tolerance = value
    if "dependents" in payload and payload["dependents"] is not None:
        value = int(payload["dependents"])
        if not (0 <= value <= 20):
            raise ProfileValidationError("dependents must be between 0 and 20")
        profile.dependents = value
    for field, minimum in (
        ("annual_income_override", 0.0),
        ("essential_monthly_override", 0.0),
        ("checking_buffer_months", 0.0),
        ("target_emergency_months", 0.0),
    ):
        if field in payload:
            value = payload[field]
            if value is not None and float(value) < minimum:
                raise ProfileValidationError(f"{field} must be >= {minimum}")
            setattr(profile, field, float(value) if value is not None else None)
    if "notes" in payload:
        profile.notes = payload["notes"]

    if commit:
        db.commit()
        db.refresh(profile)
    return profile


def _sum_balances(db: Session, household_id, account_types: set[str]) -> tuple[float, list[dict]]:
    included, _ = scope_accounts(db, household_id, account_types=list(account_types))
    balances = latest_snapshot_for_accounts(db, [a.id for a in included], today_utc())
    rows = []
    total = 0.0
    for account in included:
        balance = balances.get(str(account.id))
        if balance is None:
            balance = float(account.current_balance or 0)
        total += balance
        rows.append(
            {
                "id": str(account.id),
                "name": account.name,
                "type": account.type,
                "balance": round(balance, 2),
            }
        )
    return total, rows


def _age(birth_year: int | None, as_of: date) -> int | None:
    if birth_year is None:
        return None
    return max(as_of.year - birth_year, 0)


def derived_profile(db: Session, household_id, *, as_of: date | None = None) -> dict:
    """Merge the stored profile with measured values and expose provenance.

    Every merged field carries a ``source`` of ``profile`` (user-supplied),
    ``measured`` (transactions/balances), or ``default`` so the UI and the LLM
    can state which is which.
    """
    as_of = as_of or datetime.now(UTC).date()
    profile = get_profile(db, household_id)
    today = today_utc()
    month_start = today.replace(day=1)
    end = month_start - relativedelta(days=1)
    start = (end - relativedelta(months=11)).replace(day=1)

    cash_flow = calculate_cash_flow(db, household_id, start_date=start, end_date=end)
    months = max(1, min(12, int(cash_flow["metrics"].get("months_with_data") or 1)))
    income_months = max(1, int(cash_flow["metrics"].get("months_with_income") or months))
    measured_income = (cash_flow["metrics"]["income"] or 0.0) / (
        income_months if income_months else months
    )
    # calculate_cash_flow reports expenses as the sum of negative amounts.
    measured_expenses = abs(cash_flow["metrics"]["expenses"] or 0.0) / months
    measured_net = measured_income - measured_expenses

    essential = calculate_essential_monthly_spend(db, household_id, lookback_months=6)
    measured_essential = essential["metrics"].get("average_essential_monthly_spend") or 0.0

    monthly_income = (
        float(profile.annual_income_override) / 12
        if profile and profile.annual_income_override is not None
        else measured_income
    )
    essential_monthly = (
        float(profile.essential_monthly_override)
        if profile and profile.essential_monthly_override is not None
        else measured_essential
    )

    primary_age = _age(profile.birth_year if profile else None, as_of)
    partner_age = _age(profile.partner_birth_year if profile else None, as_of)
    ages = [a for a in (primary_age, partner_age) if a is not None]
    age = max(ages) if ages else None
    retirement_age = profile.retirement_age if profile else DEFAULT_RETIREMENT_AGE
    years_to_retirement = max(retirement_age - age, 0) if age is not None else None

    checking, checking_rows = _sum_balances(db, household_id, {"checking"})
    savings, savings_rows = _sum_balances(
        db, household_id, {"savings", "money_market", "certificate_of_deposit"}
    )
    invested, invested_rows = _sum_balances(db, household_id, {"brokerage", "retirement", "hsa"})

    return {
        "as_of": as_of.isoformat(),
        "profile_exists": profile is not None,
        "profile_id": str(profile.id) if profile else None,
        "birth_year": profile.birth_year if profile else None,
        "partner_birth_year": profile.partner_birth_year if profile else None,
        "retirement_age": retirement_age,
        "risk_tolerance": profile.risk_tolerance if profile else "moderate",
        "dependents": profile.dependents if profile else 0,
        "checking_buffer_months": (float(profile.checking_buffer_months) if profile else 1.0),
        "target_emergency_months": (float(profile.target_emergency_months) if profile else 6.0),
        "age": age,
        "primary_age": primary_age,
        "partner_age": partner_age,
        "years_to_retirement": years_to_retirement,
        "monthly_income": round(monthly_income, 2),
        "measured_monthly_income": round(measured_income, 2),
        "annual_income": round(monthly_income * 12, 2),
        "monthly_expenses": round(measured_expenses, 2),
        "monthly_essential": round(essential_monthly, 2),
        "monthly_surplus": round(monthly_income - measured_expenses, 2),
        "measured_monthly_surplus": round(measured_net, 2),
        "savings_rate": (round(measured_net / measured_income, 4) if measured_income > 0 else None),
        "checking_balance": round(checking, 2),
        "savings_balance": round(savings, 2),
        "invested_balance": round(invested, 2),
        "total_cash": round(checking + savings, 2),
        "accounts": {
            "checking": checking_rows,
            "savings": savings_rows,
            "invested": invested_rows,
        },
        "sources": {
            "income": "profile"
            if profile and profile.annual_income_override is not None
            else "measured",
            "essential_monthly": (
                "profile"
                if profile and profile.essential_monthly_override is not None
                else "measured"
            ),
            "age": "profile" if age is not None else "missing",
            "risk_tolerance": "profile" if profile else "default",
            "expenses": "measured",
        },
        "data_months_observed": months,
    }


def effective_emergency_months(
    db: Session, household_id, profile: HouseholdProfile | None
) -> float:
    """Profile wins over the legacy cash-reserve policy when it exists."""
    if profile is not None:
        return float(profile.target_emergency_months)
    policy = db.scalar(
        select(CashReservePolicy).where(CashReservePolicy.household_id == household_id)
    )
    return float(policy.target_months) if policy else 6.0


def list_accounts_for_funding(db: Session, household_id) -> list[FinancialAccount]:
    included, _ = scope_accounts(
        db,
        household_id,
        account_types=["checking", "savings", "money_market", "certificate_of_deposit"],
    )
    return included
