"""Budget configuration and status."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.budgets import calculate_budget_status
from app.database import get_db
from app.models.entities import User
from app.models.planning import Budget
from app.models.transactions import Category
from app.schemas.budgets import BudgetCreate, BudgetOut, BudgetUpdate
from app.schemas.common import Message
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member

router = APIRouter(tags=["budgets"])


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
        notes=payload.notes,
    )
    db.add(budget)
    db.commit()
    return _with_names(db, user.household_id, [budget])[0]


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


@router.get("/budgets/status")
def budget_status(
    month: date | None = Query(default=None, description="Any date in the month; defaults to this month"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return calculate_budget_status(db, user.household_id, month=month)
