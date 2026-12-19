"""Read-only deterministic analytics API.

This is the internal API used by both the frontend dashboards and the LLM
tools. Every response includes inputs, date range, account coverage,
metrics, caveats, and methodology.
"""

import json
from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import analytics
from app.database import get_db
from app.models.entities import User
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.category_suggestions import (
    plan_suggestions,
    stream_suggestions,
    suggest_categories,
)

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


@router.get("/income-allocation/transactions")
def income_allocation_transactions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    segment: str = Query(
        ...,
        pattern=(
            "^(income|investing|investment_contributions|mortgage_payments|"
            "other_investing|spending|essential|non_essential|category|"
            "other_categories|uncategorized|saving|cash_reserves|merchant|"
            "other_merchants)$"
        ),
    ),
    category: str | None = Query(default=None, max_length=160),
    essential: bool | None = Query(default=None),
    merchant_id: str | None = Query(default=None),
    merchant_name: str | None = Query(default=None, max_length=240),
    exclude_categories: list[str] = Query(default=[]),
) -> dict:
    """Transactions behind one selected income-allocation Sankey segment."""
    from app.api.transactions import _split_counts, transaction_out
    from app.models.transactions import Transaction

    resolved = analytics.income_allocation_segment_transaction_ids(
        db,
        user.household_id,
        start_date=start,
        end_date=end,
        segment=segment,
        category=category,
        essential=essential,
        merchant_id=merchant_id,
        merchant_name=merchant_name,
        exclude_categories=exclude_categories,
    )
    ids = resolved["transaction_ids"]
    max_rows = 2000
    rows = (
        db.scalars(
            select(Transaction)
            .where(
                Transaction.household_id == user.household_id,
                Transaction.id.in_(ids),
            )
            .order_by(Transaction.posted_date.desc(), Transaction.created_at.desc())
            .limit(max_rows)
        ).all()
        if ids
        else []
    )
    counts = _split_counts(db, [row.id for row in rows])
    serialized = [transaction_out(row, counts.get(row.id, 0), db) for row in rows]
    return {
        "transactions": serialized,
        "count": len(ids),
        "truncated": len(ids) > max_rows,
        "caveat": resolved["caveat"],
    }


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
        db,
        user.household_id,
        start_date=start,
        end_date=end,
        category_id=category_id,
        limit=limit,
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


@router.get("/spending/categorizer-queue")
def categorizer_queue(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
    category_name: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=200, ge=1, le=2000),
) -> dict:
    """One category's spending by merchant — the categorizer wizard's queue."""
    return analytics.categorizer_queue(
        db,
        user.household_id,
        start_date=start,
        end_date=end,
        category_name=category_name,
        limit=limit,
    )


class CategorizerSuggestionRequest(BaseModel):
    """The same period and bucket the wizard's queue is showing."""

    start: date
    end: date
    category_name: str | None = Field(default=None, max_length=120)
    limit: int = Field(default=200, ge=1, le=2000)


@router.post("/spending/categorizer-suggestions")
async def categorizer_suggestions(
    payload: CategorizerSuggestionRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    """Ask the household's own model to file the queue's merchants.

    A POST because it spends model time, not a GET: nothing here is cached or
    safe to retry for free. It writes nothing — the wizard saves the rows the
    user accepts through /merchants/bulk-categorize.
    """
    enforce_csrf(request)
    queue = analytics.categorizer_queue(
        db,
        user.household_id,
        start_date=payload.start,
        end_date=payload.end,
        category_name=payload.category_name,
        limit=payload.limit,
    )
    return await suggest_categories(
        db,
        household_id=user.household_id,
        groups=queue["metrics"]["groups"],
    )


@router.post("/spending/categorizer-suggestions/stream")
async def categorizer_suggestions_stream(
    payload: CategorizerSuggestionRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> StreamingResponse:
    """The same suggestions as NDJSON, one event per finished batch.

    The wizard files the first 30 merchants while the model works on the next
    30, instead of waiting for the whole queue behind a spinner. Batches are
    sequential on purpose: one local model on one GPU does not go faster with
    concurrent requests, and a budget keeps a large backlog from pinning the
    request indefinitely.
    """
    enforce_csrf(request)
    queue = analytics.categorizer_queue(
        db,
        user.household_id,
        start_date=payload.start,
        end_date=payload.end,
        category_name=payload.category_name,
        limit=payload.limit,
    )
    # Resolve the queue, the category list and the client before streaming: the
    # generator runs after this route returns, and it must not need the session.
    plan = plan_suggestions(
        db,
        household_id=user.household_id,
        groups=queue["metrics"]["groups"],
    )

    async def events():
        async for event in stream_suggestions(plan, is_cancelled=request.is_disconnected):
            yield json.dumps(event, default=str) + "\n"

    return StreamingResponse(
        events(),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-store",
            # nginx buffers proxied responses by default; without this the
            # wizard would still see every batch at once, at the end.
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/spending/monthly-by-category")
def monthly_by_category(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date = Query(...),
    end: date = Query(...),
) -> dict:
    return analytics.spending_monthly_by_category(
        db, user.household_id, start_date=start, end_date=end
    )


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
    comparison_range: str = Query(
        default="previous_period", pattern="^(previous_period|previous_year)$"
    ),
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
    return analytics.identify_spending_concentration(
        db, user.household_id, start_date=start, end_date=end
    )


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
    return analytics.calculate_emergency_fund_position(
        db, user.household_id, target_months=target_months
    )


@router.get("/projected-month-end-cash")
def projected_cash(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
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
    return analytics.calculate_investment_performance(db, user.household_id, start=start, end=end)


@router.get("/cash-allocation")
def cash_allocation(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return analytics.calculate_cash_allocation_summary(db, user.household_id)


@router.get("/data-quality")
def data_quality(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> dict:
    return analytics.generate_data_quality_report(db, user.household_id)
