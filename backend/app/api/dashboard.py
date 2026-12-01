"""Dashboard aggregate endpoints — one call per page where practical.

Each bundle is composed purely of deterministic analytics calls, so the
frontend receives numbers + methodology + caveats in one place.
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import analytics
from app.analytics.base import today_utc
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
    # The selected range has to govern the whole page, balances included: a
    # range that ends in the past shows the balance sheet as of that day (from
    # dated snapshots) instead of today's numbers.
    today = today_utc()
    as_of = min(end, today)
    net_worth = analytics.calculate_net_worth(db, user.household_id, as_of_date=as_of)
    assets = analytics.calculate_asset_summary(db, user.household_id, as_of_date=as_of)
    cash_flow = analytics.calculate_cash_flow(db, user.household_id, start_date=start, end_date=end)
    savings = analytics.calculate_savings_rate(
        db, user.household_id, start_date=start, end_date=end
    )
    cash = analytics.calculate_cash_allocation_summary(db, user.household_id, as_of_date=as_of)
    allocation = analytics.calculate_asset_allocation(db, user.household_id, as_of_date=as_of)
    quality = analytics.generate_data_quality_report(db, user.household_id)

    nw = net_worth["metrics"]
    am = assets["metrics"]
    cf = cash_flow["metrics"]
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat()},
        # Balances are as of this date: the range end, clamped to today.
        "as_of": as_of.isoformat(),
        "balances_are_historical": as_of < today,
        "total_assets": {
            "total_assets": am["total_assets"],
            "cash": am["cash"],
            "investments": am["investments"],
            "retirement": am["retirement"],
            "other_assets": am["other_assets"],
            "property_equity": am["property_equity"],
            "property_value": am["property_value"],
            "mortgage_balance": am["mortgage_balance"],
            "other_liabilities": am["other_liabilities"],
            "net_worth": am["net_worth"],
            "property_count": am["property_count"],
            "valued_property_count": am["valued_property_count"],
            "breakdown": am["breakdown"],
            "properties": am["properties"],
        },
        # Kept for clients that still read the old shape; the page headline is
        # total_assets now.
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
            "total_assets": assets["methodology"],
            "cash_flow": cash_flow["methodology"],
            "savings_rate": savings["methodology"],
        },
        # The savings rate re-reports the cash-flow caveats, so collapse
        # duplicates while keeping the original order.
        "caveats": list(
            dict.fromkeys(
                [
                    *assets["caveats"],
                    *net_worth["caveats"],
                    *cash_flow["caveats"],
                    *savings["caveats"],
                ]
            )
        ),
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
    comparison_range: str = Query(
        default="previous_period", pattern="^(previous_period|previous_year)$"
    ),
) -> dict:
    by_category = analytics.spending_by_category(
        db, user.household_id, start_date=start, end_date=end
    )
    by_merchant = analytics.spending_by_merchant(
        db, user.household_id, start_date=start, end_date=end
    )
    growth = analytics.identify_spending_growth(
        db, user.household_id, start_date=start, end_date=end, comparison_range=comparison_range
    )
    concentration = analytics.identify_spending_concentration(
        db, user.household_id, start_date=start, end_date=end
    )
    # Monthly series for trend chart (last 12 months).
    series_start = (start - timedelta(days=365)).replace(day=1)
    analytics.spending_by_category(db, user.household_id, start_date=series_start, end_date=end)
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
    assets = analytics.calculate_asset_summary(db, user.household_id)
    cash = analytics.calculate_cash_allocation_summary(db, user.household_id)
    allocation = analytics.calculate_asset_allocation(db, user.household_id)
    return {
        "history": history,
        "current": current,
        "total_assets": assets,
        "cash_allocation": cash,
        "asset_allocation": allocation,
        "methodology": history["methodology"],
        "caveats": [
            *history["caveats"],
            *assets["caveats"],
            *cash["caveats"],
            *allocation["caveats"],
        ],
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
    start: date | None = None,
) -> dict:
    allocation = analytics.calculate_asset_allocation(db, user.household_id, as_of_date=as_of)
    drift = analytics.calculate_allocation_drift(db, user.household_id, as_of_date=as_of)
    performance = analytics.calculate_investment_performance(
        db, user.household_id, start=start, end=as_of
    )
    quality = analytics.generate_data_quality_report(db, user.household_id)
    return {
        "allocation": allocation,
        "drift": drift,
        "performance": performance,
        "data_quality": quality,
        "methodology": {
            "allocation": allocation["methodology"],
            "drift": drift["methodology"],
            "performance": performance["methodology"],
        },
        "caveats": [*allocation["caveats"], *drift["caveats"], *performance["caveats"]],
    }
