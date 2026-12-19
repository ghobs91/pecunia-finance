"""Budget status: monthly spending ceilings measured against actual spending.

Supports optional rollover (unspent money from previous months carries forward)
and a simple, inspectable rebalance suggestion when a category is over.
"""

from __future__ import annotations

import calendar
from datetime import date

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import AnalyticResult, money, safe_div, today_utc
from app.analytics.spending import spending_by_category
from app.models.planning import Budget

WATCH_RATIO = 1.15
ROLLOVER_LOOKBACK_MONTHS = 12


def _month_bounds(month: date | None) -> tuple[date, date]:
    anchor = (month or today_utc()).replace(day=1)
    last_day = calendar.monthrange(anchor.year, anchor.month)[1]
    return anchor, anchor.replace(day=last_day)


def _created_month(budget: Budget) -> date | None:
    created = getattr(budget, "created_at", None)
    if created is None:
        return None
    if hasattr(created, "date"):
        created = created.date()
    return created.replace(day=1)


def _month_spending(
    db: Session,
    household_id,
    month_start: date,
    month_end: date,
    cache: dict[tuple[date, date], tuple[float, dict[str, float]]],
) -> tuple[float, dict[str, float]]:
    key = (month_start, month_end)
    if key in cache:
        return cache[key]
    period_end = min(month_end, today_utc()) if month_start == today_utc().replace(day=1) else month_end
    data = spending_by_category(db, household_id, start_date=month_start, end_date=period_end)
    by_category: dict[str, float] = {}
    for row in data["metrics"]["categories"]:
        cat_key = str(row["category_id"]) if row["category_id"] else "uncategorized"
        by_category[cat_key] = float(row["total"])
    cache[key] = (float(data["metrics"]["total_spending"]), by_category)
    return cache[key]


def _carried_in(
    db: Session,
    household_id,
    budget: Budget,
    target_month_start: date,
    cache: dict[tuple[date, date], tuple[float, dict[str, float]]],
) -> float:
    """Unspent budget carried into target_month_start (only positive surplus)."""
    if not getattr(budget, "rollover", False):
        return 0.0
    created = _created_month(budget)
    earliest = target_month_start - relativedelta(months=ROLLOVER_LOOKBACK_MONTHS)
    if created is not None and created > earliest:
        earliest = created
    carry = 0.0
    cursor = earliest
    while cursor < target_month_start:
        month_start, month_end = _month_bounds(cursor)
        if created is not None and month_end < created:
            cursor = cursor + relativedelta(months=1)
            continue
        total_spending, by_category = _month_spending(
            db, household_id, month_start, month_end, cache
        )
        if budget.category_id is None:
            spent = total_spending
        else:
            spent = by_category.get(str(budget.category_id), 0.0)
        effective = float(budget.amount) + carry
        carry = max(effective - spent, 0.0)
        cursor = cursor + relativedelta(months=1)
    return carry


def calculate_budget_status(
    db: Session, household_id, *, month: date | None = None, as_of: date | None = None
) -> dict:
    """Compare every active budget with what was actually spent in the month."""
    today = as_of or today_utc()
    month_start, month_end = _month_bounds(month or today)
    is_current = month_start == today.replace(day=1)
    period_end = min(month_end, today) if is_current else month_end
    days_in_month = (month_end - month_start).days + 1
    elapsed = max((period_end - month_start).days + 1, 1)

    spending_cache: dict[tuple[date, date], tuple[float, dict[str, float]]] = {}
    total_spending, by_category = _month_spending(
        db, household_id, month_start, month_end, spending_cache
    )
    name_by_category: dict[str, str] = {}
    spending = spending_by_category(db, household_id, start_date=month_start, end_date=period_end)
    for row in spending["metrics"]["categories"]:
        key = str(row["category_id"]) if row["category_id"] else "uncategorized"
        name_by_category[key] = row["category_name"]

    budgets = db.scalars(
        select(Budget)
        .where(Budget.household_id == household_id, Budget.is_active.is_(True))
        .order_by(Budget.amount.desc())
    ).all()

    days_remaining = max((month_end - today).days + 1, 0) if is_current else 0
    rows = []
    covered: set[str] = set()
    for budget in budgets:
        if budget.category_id is None:
            spent = total_spending
            label = budget.name or "All spending"
            key = "total"
        else:
            key = str(budget.category_id)
            spent = by_category.get(key, 0.0)
            covered.add(key)
            label = budget.name or name_by_category.get(key, "Category")
        amount = float(budget.amount)
        carried = _carried_in(db, household_id, budget, month_start, spending_cache)
        effective = amount + carried
        pace = effective * (elapsed / days_in_month)
        remaining = effective - spent
        projected = spent * (days_in_month / elapsed)
        if spent > effective:
            status = "over"
        elif is_current and spent > pace * WATCH_RATIO:
            status = "watch"
        else:
            status = "on_track"
        daily_allowance = (
            max(remaining, 0.0) / max(days_remaining, 1) if is_current else None
        )
        rows.append(
            {
                "budget_id": str(budget.id),
                "category_id": str(budget.category_id) if budget.category_id else None,
                "name": label,
                "amount": money(amount),
                "rollover": bool(getattr(budget, "rollover", False)),
                "carried_in": money(carried),
                "effective_amount": money(effective),
                "spent": money(spent),
                "remaining": money(remaining),
                "left_to_spend": money(max(remaining, 0.0)),
                "percent_used": money(safe_div(spent, effective), 4),
                "pace": money(pace),
                "pace_delta": money(spent - pace),
                "projected_spend": money(projected),
                "days_remaining": days_remaining,
                "daily_allowance": money(daily_allowance) if daily_allowance is not None else None,
                "status": status,
                "is_overall": budget.category_id is None,
                "rebalance": None,
            }
        )

    # Rebalance suggestions: where an over budget has a gap, list other
    # categories with unspent budget that could cover it. Purely advisory.
    under = [r for r in rows if r["remaining"] > 0 and not r["is_overall"] and r["status"] != "over"]
    for row in rows:
        if row["status"] != "over":
            continue
        gap = abs(row["remaining"])
        sources = []
        remaining_gap = gap
        for candidate in sorted(under, key=lambda r: r["remaining"], reverse=True):
            if candidate["budget_id"] == row["budget_id"] or remaining_gap <= 0:
                continue
            move = min(candidate["remaining"], remaining_gap)
            sources.append(
                {
                    "budget_id": candidate["budget_id"],
                    "name": candidate["name"],
                    "remaining": candidate["remaining"],
                    "suggested_amount": money(move),
                }
            )
            remaining_gap -= move
        row["rebalance"] = {
            "gap": money(gap),
            "sources": sources,
            "fully_covered": remaining_gap <= 0,
        }

    rows.sort(key=lambda r: r["percent_used"] or 0, reverse=True)

    overall = [r for r in rows if r["is_overall"]]
    category_rows = [r for r in rows if not r["is_overall"]]
    unbudgeted = [
        {
            "category_id": None if key == "uncategorized" else key,
            "name": name_by_category.get(key, "Uncategorized"),
            "spent": money(amount),
        }
        for key, amount in sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)
        if key not in covered and amount > 0
    ]

    budgeted_amount = sum(r["amount"] for r in category_rows) + sum(r["amount"] for r in overall)
    spent_against_budgets = (
        sum(r["spent"] for r in overall)
        if overall
        else sum(r["spent"] for r in category_rows)
    )

    caveats = [
        "Budgets are monthly ceilings. Budgets with rollover enabled carry only unspent "
        "surplus from previous months (positive carry, never debt), capped at a 12-month "
        "lookback; budgets without rollover start fresh each month.",
        "Spending excludes transfers between accounts and includes split transactions at "
        "their split amounts, so moving money around never counts as spending.",
    ]
    if is_current:
        caveats.append(
            f"The month is in progress ({elapsed} of {days_in_month} days), so 'spent' is "
            "to date and 'projected' is the current run rate, not a promise."
        )
    if not budgets:
        caveats.append("No budgets are set, so there is nothing to compare spending against.")

    return AnalyticResult(
        name="calculate_budget_status",
        inputs={"month": month_start.isoformat()},
        date_range={"start": month_start.isoformat(), "end": period_end.isoformat()},
        included_accounts=[],
        excluded_accounts=[],
        metrics={
            "month": month_start.isoformat(),
            "is_current_month": is_current,
            "days_in_month": days_in_month,
            "days_elapsed": elapsed,
            "days_remaining": days_remaining,
            "budgets": rows,
            "total_spending": money(total_spending),
            "budgeted_amount": money(budgeted_amount),
            "spent_against_budgets": money(spent_against_budgets),
            "unbudgeted": unbudgeted,
            "unbudgeted_spending": money(sum(u["spent"] for u in unbudgeted)),
            "total_carried_in": money(sum(r["carried_in"] for r in rows)),
            "total_left_to_spend": money(sum(r["left_to_spend"] for r in rows)),
            "over_count": sum(1 for r in rows if r["status"] == "over"),
            "watch_count": sum(1 for r in rows if r["status"] == "watch"),
            "has_overall_budget": bool(overall),
        },
        caveats=caveats,
        methodology=(
            "Each budget is compared with spending in the same calendar month, from "
            "non-transfer posted transactions grouped by category with splits attributed "
            "per split, net of linked refunds. A budget with no category is an overall "
            "ceiling and is measured against total spending; otherwise a category budget "
            "is measured against that category only. Rollover adds positive unspent "
            "surplus from prior months to the ceiling. 'Pace' is the share of the "
            "effective budget the elapsed days imply, and anything more than 15% ahead of "
            "pace is flagged while the month is open."
        ),
    ).as_dict()
