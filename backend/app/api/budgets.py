"""Budget configuration, templates, rebalancing, and status."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import today_utc
from app.analytics.budgets import calculate_budget_status
from app.analytics.spending import spending_by_category
from app.database import get_db
from app.models.entities import User
from app.models.planning import Budget
from app.models.transactions import Category
from app.schemas.budgets import (
    BudgetCreate,
    BudgetOut,
    BudgetRebalanceRequest,
    BudgetRebalanceResponse,
    BudgetSuggestionOut,
    BudgetTemplateApplyResponse,
    BudgetTemplateItem,
    BudgetTemplateOut,
    BudgetUpdate,
)
from app.schemas.common import Message
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member

router = APIRouter(tags=["budgets"])

HISTORY_MONTHS = 3
TEMPLATE_IDS = ("essential_first", "three_month_average", "trimmed_ten")


def _with_names(db: Session, household_id, budgets: list[Budget]) -> list[BudgetOut]:
    ids = [b.category_id for b in budgets if b.category_id is not None]
    names: dict[str, str] = {}
    if ids:
        names = {
            str(c.id): c.name
            for c in db.scalars(select(Category).where(Category.id.in_(ids))).all()
        }
    return [
        BudgetOut(
            id=b.id,
            name=b.name,
            category_id=b.category_id,
            category_name=names.get(str(b.category_id)) if b.category_id else None,
            amount=float(b.amount),
            period=b.period,
            is_active=b.is_active,
            rollover=bool(b.rollover),
            notes=b.notes,
        )
        for b in budgets
    ]


def _default_name(db: Session, household_id, category_id) -> str:
    if category_id is None:
        return "All spending"
    category = db.get(Category, category_id)
    if category is None or category.household_id != household_id:
        raise HTTPException(404, "Category not found")
    return category.name


def _round5(amount: float) -> float:
    return max(5.0, round(amount / 5.0) * 5.0)


def _history(db: Session, household_id) -> tuple[list[dict], int]:
    """Category averages over the previous complete months (up to 3)."""
    today = today_utc()
    current_start = today.replace(day=1)
    totals: dict[str, dict] = {}
    active_months = 0
    for offset in range(1, HISTORY_MONTHS + 1):
        start = current_start - relativedelta(months=offset)
        end = start + relativedelta(months=1) - timedelta(days=1)
        result = spending_by_category(db, household_id, start_date=start, end_date=end)
        metrics = result["metrics"]
        if float(metrics.get("total_spending") or 0) > 0:
            active_months += 1
        for row in metrics["categories"]:
            if not row.get("category_id"):
                continue
            entry = totals.setdefault(
                str(row["category_id"]),
                {"category_id": row["category_id"], "category_name": row["category_name"], "total": 0.0},
            )
            entry["total"] += float(row["total"])
    if active_months == 0:
        return [], 0
    rows = [
        {
            "category_id": entry["category_id"],
            "category_name": entry["category_name"],
            "average_monthly": entry["total"] / active_months,
        }
        for entry in totals.values()
        if entry["total"] > 0
    ]
    rows.sort(key=lambda r: r["average_monthly"], reverse=True)
    return rows, active_months


def _templates(db: Session, household_id) -> list[BudgetTemplateOut]:
    rows, months = _history(db, household_id)
    if not rows:
        return [
            BudgetTemplateOut(
                id="essential_first",
                name="Essentials first",
                description="Budget your essential categories at their recent monthly average. Import transactions to generate amounts.",
                total=0.0,
                items=[],
            ),
            BudgetTemplateOut(
                id="three_month_average",
                name="Three-month average",
                description="Every spending category at its average of the last up to three months.",
                total=0.0,
                items=[],
            ),
            BudgetTemplateOut(
                id="trimmed_ten",
                name="Trim 10%",
                description="The three-month average for every category, trimmed by 10%.",
                total=0.0,
                items=[],
            ),
        ]
    essential_ids = {
        str(c.id)
        for c in db.scalars(
            select(Category).where(Category.household_id == household_id, Category.is_essential.is_(True))
        ).all()
    }
    out: list[BudgetTemplateOut] = []
    for template_id, name, description in (
        ("essential_first", "Essentials first", "Budget your essential categories at their recent monthly average."),
        ("three_month_average", "Three-month average", "Every spending category at its average of the last up to three months."),
        ("trimmed_ten", "Trim 10%", "The three-month average for every category, trimmed by 10%."),
    ):
        items = []
        for row in rows:
            if template_id == "essential_first" and str(row["category_id"]) not in essential_ids:
                continue
            factor = 0.9 if template_id == "trimmed_ten" else 1.0
            items.append(
                BudgetTemplateItem(
                    category_id=row["category_id"],
                    category_name=row["category_name"],
                    amount=_round5(row["average_monthly"] * factor),
                    basis=f"{months} month(s) of spending history",
                )
            )
        out.append(
            BudgetTemplateOut(
                id=template_id,
                name=name,
                description=description,
                total=round(sum(i.amount for i in items), 2),
                items=items,
            )
        )
    return out


@router.get("/budgets", response_model=list[BudgetOut])
def list_budgets(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[BudgetOut]:
    budgets = db.scalars(
        select(Budget)
        .where(Budget.household_id == user.household_id)
        .order_by(Budget.category_id.is_(None).desc(), Budget.amount.desc())
    ).all()
    return _with_names(db, user.household_id, list(budgets))


@router.post("/budgets", response_model=BudgetOut, status_code=201)
def create_budget(
    payload: BudgetCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> BudgetOut:
    enforce_csrf(request)
    name = payload.name or _default_name(db, user.household_id, payload.category_id)
    existing = db.scalar(
        select(Budget).where(
            Budget.household_id == user.household_id,
            Budget.category_id == payload.category_id,
            Budget.is_active.is_(True),
        )
    )
    if existing is not None:
        raise HTTPException(
            409,
            f"A budget for '{existing.name}' already exists; edit it instead of adding a second one.",
        )
    budget = Budget(
        household_id=user.household_id,
        category_id=payload.category_id,
        name=name,
        amount=payload.amount,
        rollover=payload.rollover,
        notes=payload.notes,
    )
    db.add(budget)
    db.commit()
    return _with_names(db, user.household_id, [budget])[0]


@router.get("/budgets/templates", response_model=list[BudgetTemplateOut])
def list_budget_templates(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[BudgetTemplateOut]:
    return _templates(db, user.household_id)


@router.post("/budgets/templates/{template_id}/apply", response_model=BudgetTemplateApplyResponse)
def apply_budget_template(
    template_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> BudgetTemplateApplyResponse:
    enforce_csrf(request)
    if template_id not in TEMPLATE_IDS:
        raise HTTPException(404, "Budget template not found")
    template = next(t for t in _templates(db, user.household_id) if t.id == template_id)
    if not template.items:
        raise HTTPException(400, "No spending history yet; import transactions before applying a template")
    existing_ids = {
        b.category_id
        for b in db.scalars(
            select(Budget).where(
                Budget.household_id == user.household_id,
                Budget.is_active.is_(True),
            )
        ).all()
    }
    created: list[Budget] = []
    skipped: list[dict] = []
    for item in template.items:
        if item.category_id in existing_ids:
            skipped.append(
                {
                    "category_id": str(item.category_id),
                    "category_name": item.category_name,
                    "reason": "A budget already exists for this category",
                }
            )
            continue
        budget = Budget(
            household_id=user.household_id,
            category_id=item.category_id,
            name=item.category_name,
            amount=item.amount,
        )
        db.add(budget)
        created.append(budget)
    db.commit()
    return BudgetTemplateApplyResponse(
        template_id=template.id,
        created=_with_names(db, user.household_id, created),
        skipped=skipped,
    )


@router.get("/budgets/suggestions", response_model=list[BudgetSuggestionOut])
def budget_suggestions(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[BudgetSuggestionOut]:
    rows, months = _history(db, user.household_id)
    return [
        BudgetSuggestionOut(
            category_id=row["category_id"],
            category_name=row["category_name"],
            average_monthly=round(row["average_monthly"], 2),
            suggested_amount=_round5(row["average_monthly"]),
            months_considered=months,
        )
        for row in rows
    ]


@router.get("/budgets/status")
def budget_status(
    month: date | None = Query(default=None, description="Any date in the month; defaults to this month"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return calculate_budget_status(db, user.household_id, month=month)


@router.post("/budgets/{budget_id}/rebalance", response_model=BudgetRebalanceResponse)
def rebalance_budget(
    budget_id: uuid.UUID,
    payload: BudgetRebalanceRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> BudgetRebalanceResponse:
    """Move part of another budget's ceiling into this (over-budget) one."""
    enforce_csrf(request)
    to_budget = db.get(Budget, budget_id)
    if to_budget is None or to_budget.household_id != user.household_id or not to_budget.is_active:
        raise HTTPException(404, "Budget not found")
    if payload.from_budget_id == budget_id:
        raise HTTPException(422, "Choose a different budget to move money from")
    from_budget = db.get(Budget, payload.from_budget_id)
    if (
        from_budget is None
        or from_budget.household_id != user.household_id
        or not from_budget.is_active
    ):
        raise HTTPException(404, "Source budget not found")
    if payload.amount >= float(from_budget.amount) - 0.009:
        raise HTTPException(
            422,
            f"Moving that much would leave '{from_budget.name}' empty; move less than "
            f"{float(from_budget.amount):.2f}",
        )
    from_budget.amount = round(float(from_budget.amount) - payload.amount, 2)
    to_budget.amount = round(float(to_budget.amount) + payload.amount, 2)
    db.commit()
    out = _with_names(db, user.household_id, [from_budget, to_budget])
    by_id = {b.id: b for b in out}
    return BudgetRebalanceResponse(
        moved=payload.amount,
        from_budget=by_id[from_budget.id],
        to_budget=by_id[to_budget.id],
        status=calculate_budget_status(db, user.household_id),
    )


@router.patch("/budgets/{budget_id}", response_model=BudgetOut)
def update_budget(
    budget_id: uuid.UUID,
    payload: BudgetUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> BudgetOut:
    enforce_csrf(request)
    budget = db.get(Budget, budget_id)
    if budget is None or budget.household_id != user.household_id:
        raise HTTPException(404, "Budget not found")
    if payload.amount is not None:
        budget.amount = payload.amount
    if payload.name is not None:
        budget.name = payload.name
    if payload.is_active is not None:
        budget.is_active = payload.is_active
    if payload.rollover is not None:
        budget.rollover = payload.rollover
    if payload.notes is not None:
        budget.notes = payload.notes
    db.commit()
    return _with_names(db, user.household_id, [budget])[0]


@router.delete("/budgets/{budget_id}", response_model=Message)
def delete_budget(
    budget_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    budget = db.get(Budget, budget_id)
    if budget is None or budget.household_id != user.household_id:
        raise HTTPException(404, "Budget not found")
    db.delete(budget)
    db.commit()
    return Message(detail="budget deleted")
