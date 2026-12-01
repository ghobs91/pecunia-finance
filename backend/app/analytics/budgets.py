"""Budget status: monthly spending ceilings measured against actual spending."""

from __future__ import annotations

import calendar
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import AnalyticResult, money, safe_div, today_utc
from app.analytics.spending import spending_by_category
from app.models.planning import Budget

WATCH_RATIO = 1.15


def _month_bounds(month: date | None) -> tuple[date, date]:
    anchor = (month or today_utc()).replace(day=1)
    last_day = calendar.monthrange(anchor.year, anchor.month)[1]
    return anchor, anchor.replace(day=last_day)


def calculate_budget_status(
    db: Session, household_id, *, month: date | None = None, as_of: date | None = None
) -> dict:
    """Compare every active budget with what was actually spent in the month.

    The current month is measured to date, so "spent" is what has happened and
    the projection is the run rate — the two are never mixed into one number.
    """
    today = as_of or today_utc()
    month_start, month_end = _month_bounds(month or today)
    is_current = month_start == today.replace(day=1)
    period_end = min(month_end, today) if is_current else month_end
    days_in_month = (month_end - month_start).days + 1
    elapsed = max((period_end - month_start).days + 1, 1)

    spending = spending_by_category(db, household_id, start_date=month_start, end_date=period_end)
    by_category: dict[str, float] = {}
    name_by_category: dict[str, str] = {}
    for row in spending["metrics"]["categories"]:
        key = str(row["category_id"]) if row["category_id"] else "uncategorized"
        by_category[key] = row["total"]
        name_by_category[key] = row["category_name"]
    total_spending = spending["metrics"]["total_spending"]

    budgets = db.scalars(
        select(Budget)
        .where(Budget.household_id == household_id, Budget.is_active.is_(True))
        .order_by(Budget.amount.desc())
    ).all()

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
        pace = amount * (elapsed / days_in_month)
        remaining = amount - spent
        projected = spent * (days_in_month / elapsed)
        if spent > amount:
            status = "over"
        elif is_current and spent > pace * WATCH_RATIO:
            status = "watch"
        else:
            status = "on_track"
        rows.append(
            {
                "budget_id": str(budget.id),
                "category_id": str(budget.category_id) if budget.category_id else None,
                "name": label,
                "amount": money(amount),
                "spent": money(spent),
                "remaining": money(remaining),
                "percent_used": money(safe_div(spent, amount), 4),
                "pace": money(pace),
                "pace_delta": money(spent - pace),
                "projected_spend": money(projected),
                "status": status,
                "is_overall": budget.category_id is None,
            }
        )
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
        "Budgets are monthly ceilings with no rollover: unspent money does not carry "
        "into the next month, and overspending is not netted against a good month.",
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
            "budgets": rows,
            "total_spending": money(total_spending),
            "budgeted_amount": money(budgeted_amount),
            "spent_against_budgets": money(spent_against_budgets),
            "unbudgeted": unbudgeted,
            "unbudgeted_spending": money(sum(u["spent"] for u in unbudgeted)),
            "over_count": sum(1 for r in rows if r["status"] == "over"),
            "watch_count": sum(1 for r in rows if r["status"] == "watch"),
            "has_overall_budget": bool(overall),
        },
        caveats=caveats,
        methodology=(
            "Each budget is compared with spending in the same calendar month, from "
            "non-transfer posted transactions grouped by category with splits attributed "
            "per split. A budget with no category is an overall ceiling and is measured "
            "against total spending; otherwise a category budget is measured against that "
            "category only. 'Pace' is the share of the budget the elapsed days imply, and "
            "anything more than 15% ahead of pace is flagged while the month is open."
        ),
    ).as_dict()
