"""Recurring rules: the user-confirmed side of recurring detection.

Detection (`GET /recurring`) is read-only and statistical. Nothing here runs
automatically: a candidate only becomes a rule when a member confirms it, and
the month-end cash projection only uses active rules.
"""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.recurring import detect_recurring_expenses
from app.database import get_db
from app.models.accounts import FinancialAccount
from app.models.entities import User
from app.models.transactions import Category, Merchant, RecurringTransactionRule, Transaction
from app.schemas.recurring import (
    DismissRequest,
    RecurringOverview,
    RecurringRuleCreate,
    RecurringRuleOut,
    RecurringRuleUpdate,
)
from app.security.csrf import enforce_csrf
from app.security.deps import require_member
from app.services.recurring import (
    SOURCE_DISMISSED,
    candidate_facts,
    confirm_candidate,
    dismiss_candidate,
    next_expected_date,
    reactivate,
    rule_anomaly,
    rule_matches_candidate,
)

router = APIRouter(prefix="/recurring", tags=["recurring"])


def _rule_out(db: Session, rule: RecurringTransactionRule) -> RecurringRuleOut:
    account = db.get(FinancialAccount, rule.account_id) if rule.account_id else None
    category = db.get(Category, rule.category_id) if rule.category_id else None
    payload = RecurringRuleOut.model_validate(rule)
    payload.account_name = account.name if account else None
    payload.category_name = category.name if category else None
    payload.status = rule_anomaly(rule, date.today())
    return payload


def _get_rule(db: Session, rule_id: uuid.UUID, user: User) -> RecurringTransactionRule:
    rule = db.get(RecurringTransactionRule, rule_id)
    if rule is None or rule.household_id != user.household_id:
        raise HTTPException(status_code=404, detail="Rule not found")
    return rule


@router.get("", response_model=RecurringOverview)
def recurring_overview(db: Session = Depends(get_db), user: User = Depends(require_member)):
    """Candidates that still need a decision, plus every rule already stored."""
    detected = detect_recurring_expenses(db, user.household_id)
    metrics = detected["metrics"]
    rules = db.scalars(
        select(RecurringTransactionRule)
        .where(RecurringTransactionRule.household_id == user.household_id)
        .order_by(RecurringTransactionRule.is_active.desc(), RecurringTransactionRule.created_at)
    ).all()
    return RecurringOverview(
        candidates=metrics["candidates"],
        rules=[_rule_out(db, r) for r in rules],
        dismissed_count=metrics.get("dismissed_count", 0),
    )


@router.get("/candidates/{account_id}/{name}/facts")
def candidate_facts_endpoint(
    account_id: uuid.UUID,
    name: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
):
    """Prefill data for the confirmation form (cadence, last date, category)."""
    account = db.get(FinancialAccount, account_id)
    if account is None or account.household_id != user.household_id:
        raise HTTPException(status_code=404, detail="Account not found")
    merchant = db.scalar(
        select(Merchant).where(
            Merchant.household_id == user.household_id,
            Merchant.name == name,
        )
    )
    return candidate_facts(
        db,
        user.household_id,
        account_id=account_id,
        merchant_id=merchant.id if merchant else None,
        name=name,
    )


@router.post("/rules", response_model=RecurringRuleOut, status_code=status.HTTP_201_CREATED)
def create_rule(
    payload: RecurringRuleCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
):
    enforce_csrf(request)
    if payload.account_id:
        account = db.get(FinancialAccount, payload.account_id)
        if account is None or account.household_id != user.household_id:
            raise HTTPException(status_code=404, detail="Account not found")
    if payload.merchant_id:
        merchant = db.get(Merchant, payload.merchant_id)
        if merchant is None or merchant.household_id != user.household_id:
            raise HTTPException(status_code=404, detail="Merchant not found")
    if payload.category_id:
        category = db.get(Category, payload.category_id)
        if category is None or category.household_id != user.household_id:
            raise HTTPException(status_code=404, detail="Category not found")

    duplicate = db.scalar(
        select(RecurringTransactionRule).where(
            RecurringTransactionRule.household_id == user.household_id,
            RecurringTransactionRule.description_pattern == payload.name,
            RecurringTransactionRule.is_active.is_(True),
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=409, detail=f"A recurring rule for '{payload.name}' already exists"
        )

    rule = confirm_candidate(
        db,
        user.household_id,
        account_id=payload.account_id,
        merchant_id=payload.merchant_id,
        name=payload.name,
        expected_amount=payload.expected_amount,
        frequency=payload.frequency,
        day_of_month=payload.day_of_month,
        category_id=payload.category_id,
        amount_tolerance=payload.amount_tolerance,
    )
    return _rule_out(db, rule)


@router.patch("/rules/{rule_id}", response_model=RecurringRuleOut)
def update_rule(
    rule_id: uuid.UUID,
    payload: RecurringRuleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
):
    enforce_csrf(request)
    rule = _get_rule(db, rule_id, user)
    fields = payload.model_dump(exclude_unset=True)

    if "category_id" in fields and fields["category_id"]:
        category = db.get(Category, fields["category_id"])
        if category is None or category.household_id != user.household_id:
            raise HTTPException(status_code=404, detail="Category not found")
    for key, value in fields.items():
        setattr(rule, key, value)
    # An explicitly supplied date wins over the cadence, because only the user knows
    # when a charge actually moved.
    if ("frequency" in fields or "day_of_month" in fields) and "next_expected_date" not in fields:
        rule.next_expected_date = next_expected_date(
            rule.last_matched_date or date.today(), rule.frequency, rule.day_of_month
        )
    if fields.get("is_active") is True and rule.source == SOURCE_DISMISSED:
        rule.source = "user"
        rule.confidence = 1.0
    db.commit()
    db.refresh(rule)
    return _rule_out(db, rule)


@router.post("/rules/{rule_id}/activate", response_model=RecurringRuleOut)
def activate_rule(
    rule_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
):
    """Un-dismiss or un-pause a rule."""
    enforce_csrf(request)
    rule = _get_rule(db, rule_id, user)
    return _rule_out(db, reactivate(db, rule))


@router.delete("/rules/{rule_id}", status_code=status.HTTP_200_OK)
def delete_rule(
    rule_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
):
    enforce_csrf(request)
    rule = _get_rule(db, rule_id, user)
    db.query(Transaction).filter(Transaction.recurring_rule_id == rule.id).update(
        {Transaction.recurring_rule_id: None}
    )
    db.delete(rule)
    db.commit()
    return {"detail": "Rule removed"}


@router.post("/dismiss", response_model=RecurringRuleOut)
def dismiss(
    payload: DismissRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
):
    """Remember that a candidate is not recurring, so it stops appearing."""
    enforce_csrf(request)
    for candidate_rule in db.scalars(
        select(RecurringTransactionRule).where(
            RecurringTransactionRule.household_id == user.household_id,
            RecurringTransactionRule.is_active.is_(True),
        )
    ).all():
        if rule_matches_candidate(
            candidate_rule,
            account_id=payload.account_id,
            merchant_id=payload.merchant_id,
            name=payload.name,
        ):
            raise HTTPException(
                status_code=409,
                detail=f"'{payload.name}' is already tracked as a recurring rule",
            )
    rule = dismiss_candidate(
        db,
        user.household_id,
        account_id=payload.account_id,
        merchant_id=payload.merchant_id,
        name=payload.name,
    )
    return _rule_out(db, rule)
