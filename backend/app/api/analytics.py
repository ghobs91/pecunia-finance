"""Read-only deterministic analytics API.

This is the internal API used by both the frontend dashboards and the LLM
tools. Every response includes inputs, date range, account coverage,
metrics, caveats, and methodology.
"""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import analytics
from app.database import get_db
from app.models.entities import User
from app.security.deps import get_current_user

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/net-worth")
def net_worth(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    as_of: date | None = None,
) -> dict:
    return analytics.calculate_net_worth(db, user.household_id, as_of_date=as_of)


@router.get("/net-worth/history")
def net_worth_history(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    interval: str = Query(default="monthly", pattern="^(daily|weekly|monthly|quarterly)$"),
) -> dict:
    return analytics.calculate_net_worth_history(
        db, user.household_id, start_date=start, end_date=end, interval=interval
    )


@router.get("/cash-flow")
def cash_flow(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    return analytics.calculate_cash_flow(db, user.household_id, start_date=start, end_date=end)


@router.get("/income-allocation")
def income_allocation(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    return analytics.calculate_income_allocation(
        db, user.household_id, start_date=start, end_date=end
    )


@router.get("/savings-rate")
def savings_rate(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    return analytics.calculate_savings_rate(db, user.household_id, start_date=start, end_date=end)


@router.get("/spending/by-category")
def spending_by_category(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    return analytics.spending_by_category(db, user.household_id, start_date=start, end_date=end)


@router.get("/spending/by-merchant")
def spending_by_merchant(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    category_id: UUID | None = None,
    limit: int = Query(default=25, ge=1, le=200),
) -> dict:
    return analytics.spending_by_merchant(
        db, user.household_id, start_date=start, end_date=end,
        category_id=category_id, limit=limit,
    )


@router.get("/spending/category-merchant-flows")
def category_merchant_flows(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    limit: int = Query(default=200, ge=1, le=2000),
) -> dict:
    return analytics.spending_category_merchant_flows(
        db, user.household_id, start_date=start, end_date=end, limit=limit
    )


@router.get("/spending/monthly-by-category")
def monthly_by_category(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    return analytics.spending_monthly_by_category(db, user.household_id, start_date=start, end_date=end)


@router.get("/spending/category-trend")
def category_trend(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    category_id: UUID = Query(...),
    months: int = Query(default=12, ge=2, le=60),
) -> dict:
    return analytics.category_trend(db, user.household_id, category_id=category_id, months=months)


@router.get("/spending/growth")
def spending_growth(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    comparison_range: str = Query(default="previous_period", pattern="^(previous_period|previous_year)$"),
) -> dict:
    return analytics.identify_spending_growth(
        db, user.household_id, start_date=start, end_date=end, comparison_range=comparison_range
    )


@router.get("/spending/concentration")
def spending_concentration(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    return analytics.identify_spending_concentration(db, user.household_id, start_date=start, end_date=end)


@router.get("/unusual-transactions")
def unusual_transactions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    account_id: UUID | None = None,
) -> dict:
    return analytics.detect_unusual_transactions(
        db, user.household_id, account_id=account_id, start_date=start, end_date=end
    )


@router.get("/recurring-expenses")
def recurring_expenses(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    return analytics.detect_recurring_expenses(db, user.household_id)


@router.get("/essential-monthly-spend")
def essential_monthly_spend(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    lookback_months: int = Query(default=6, ge=1, le=24),
) -> dict:
    return analytics.calculate_essential_monthly_spend(
        db, user.household_id, lookback_months=lookback_months
    )


@router.get("/emergency-fund")
def emergency_fund(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    target_months: float | None = Query(default=None, ge=0, le=60),
) -> dict:
    return analytics.calculate_emergency_fund_position(db, user.household_id, target_months=target_months)


@router.get("/projected-month-end-cash")
def projected_cash(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    return analytics.project_month_end_cash_balance(db, user.household_id)


@router.get("/asset-allocation")
def asset_allocation(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    as_of: date | None = None,
) -> dict:
    return analytics.calculate_asset_allocation(db, user.household_id, as_of_date=as_of)


@router.get("/allocation-drift")
def allocation_drift(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    as_of: date | None = None,
) -> dict:
    return analytics.calculate_allocation_drift(db, user.household_id, as_of_date=as_of)


@router.get("/investment-performance")
def investment_performance(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date | None = None,
    end: date | None = None,
) -> dict:
    return analytics.calculate_investment_performance(
        db, user.household_id, start=start, end=end
    )


@router.get("/cash-allocation")
def cash_allocation(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    return analytics.calculate_cash_allocation_summary(db, user.household_id)


@router.get("/data-quality")
def data_quality(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> dict:
    return analytics.generate_data_quality_report(db, user.household_id)
