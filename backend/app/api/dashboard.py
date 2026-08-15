"""Dashboard aggregate endpoints — one call per page where practical.

Each bundle is composed purely of deterministic analytics calls, so the
frontend receives numbers + methodology + caveats in one place.
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import analytics
from app.database import get_db
from app.llm.service import generate_financial_brief
from app.models.entities import User
from app.security.deps import get_current_user

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def _range(start: date, end: date) -> tuple[date, date]:
    return start, end


@router.get("/overview")
async def overview(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    net_worth = analytics.calculate_net_worth(db, user.household_id)
    cash_flow = analytics.calculate_cash_flow(db, user.household_id, start_date=start, end_date=end)
    savings = analytics.calculate_savings_rate(db, user.household_id, start_date=start, end_date=end)
    cash = analytics.calculate_cash_allocation_summary(db, user.household_id)
    allocation = analytics.calculate_asset_allocation(db, user.household_id)
    quality = analytics.generate_data_quality_report(db, user.household_id)

    nw = net_worth["metrics"]
    cf = cash_flow["metrics"]
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "net_worth": nw,
        "cash_available": cash["metrics"].get("total_cash"),
        "investment_value": allocation["metrics"].get("total_investable_value"),
        "liabilities": nw.get("liabilities"),
        "cash_flow": cf,
        "savings_rate": savings["metrics"],
        "data_freshness": {
            "overall_quality": quality["metrics"]["overall_quality"],
            "latest_import_at": quality["metrics"]["latest_import_at"],
            "issues": quality["metrics"]["issues"],
        },
        "methodology": {
            "net_worth": net_worth["methodology"],
            "cash_flow": cash_flow["methodology"],
            "savings_rate": savings["methodology"],
        },
        "caveats": [*net_worth["caveats"], *cash_flow["caveats"], *savings["caveats"]],
    }


@router.get("/overview/brief")
async def overview_brief(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    persist: bool = Query(default=False),
) -> dict:
    """AI financial brief; deterministic bundle always included."""
    return await generate_financial_brief(
        db,
        household_id=user.household_id,
        user=user,
        spec={"start": start.isoformat(), "end": end.isoformat()},
        persist_report=persist,
    )


@router.get("/spending")
def spending(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    comparison_range: str = Query(default="previous_period", pattern="^(previous_period|previous_year)$"),
) -> dict:
    by_category = analytics.spending_by_category(db, user.household_id, start_date=start, end_date=end)
    by_merchant = analytics.spending_by_merchant(db, user.household_id, start_date=start, end_date=end)
    growth = analytics.identify_spending_growth(
        db, user.household_id, start_date=start, end_date=end, comparison_range=comparison_range
    )
    concentration = analytics.identify_spending_concentration(
        db, user.household_id, start_date=start, end_date=end
    )
    # Monthly series for trend chart (last 12 months).
    series_start = (start - timedelta(days=365)).replace(day=1)
    analytics.spending_by_category(
        db, user.household_id, start_date=series_start, end_date=end
    )
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        "by_category": by_category,
        "by_merchant": by_merchant,
        "growth": growth,
        "concentration": concentration,
        "monthly_series_hint": {"start": series_start.isoformat(), "end": end.isoformat()},
        "methodology": {
            "by_category": by_category["methodology"],
            "growth": growth["methodology"],
        },
        "caveats": [*by_category["caveats"], *growth["caveats"]],
    }


@router.get("/net-worth")
def net_worth_page(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    interval: str = Query(default="monthly", pattern="^(daily|weekly|monthly|quarterly)$"),
) -> dict:
    history = analytics.calculate_net_worth_history(
        db, user.household_id, start_date=start, end_date=end, interval=interval
    )
    current = analytics.calculate_net_worth(db, user.household_id)
    cash = analytics.calculate_cash_allocation_summary(db, user.household_id)
    allocation = analytics.calculate_asset_allocation(db, user.household_id)
    return {
        "history": history,
        "current": current,
        "cash_allocation": cash,
        "asset_allocation": allocation,
        "methodology": history["methodology"],
        "caveats": [*history["caveats"], *cash["caveats"], *allocation["caveats"]],
    }


@router.get("/cash-planning")
def cash_planning(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    target_months: float | None = Query(default=None, ge=0, le=60),
) -> dict:
    reserve = analytics.calculate_emergency_fund_position(
        db, user.household_id, target_months=target_months
    )
    essential = analytics.calculate_essential_monthly_spend(db, user.household_id)
    projection = analytics.project_month_end_cash_balance(db, user.household_id)
    cash = analytics.calculate_cash_allocation_summary(db, user.household_id)
    recurring = analytics.detect_recurring_expenses(db, user.household_id)
    return {
        "reserve_position": reserve,
        "essential_spend": essential,
        "projection": projection,
        "cash_allocation": cash,
        "recurring": recurring,
        "methodology": {
            "reserve": reserve["methodology"],
            "projection": projection["methodology"],
        },
        "caveats": [*reserve["caveats"], *projection["caveats"], *essential["caveats"]],
    }


@router.get("/investments")
def investments(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    as_of: date | None = None,
) -> dict:
    allocation = analytics.calculate_asset_allocation(db, user.household_id, as_of_date=as_of)
    drift = analytics.calculate_allocation_drift(db, user.household_id, as_of_date=as_of)
    quality = analytics.generate_data_quality_report(db, user.household_id)
    return {
        "allocation": allocation,
        "drift": drift,
        "data_quality": quality,
        "methodology": {
            "allocation": allocation["methodology"],
            "drift": drift["methodology"],
        },
        "caveats": [*allocation["caveats"], *drift["caveats"]],
    }
