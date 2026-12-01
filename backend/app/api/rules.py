"""Categorization rules and merchant management."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.imports.csv_import import normalize_text
from app.models.entities import User
from app.models.transactions import CategorizationRule, Category, Merchant, Transaction
from app.schemas.common import Message
from app.schemas.rules import (
    MerchantCreate,
    MerchantOut,
    MerchantUpdate,
    RuleApplyRequest,
    RuleApplyResponse,
    RuleCreate,
    RuleOut,
    RulePreviewResponse,
    RuleUpdate,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.rules import (
    apply_rules,
    count_matches,
    transactions_for_pattern,
)

router = APIRouter(tags=["rules"])


def _rule_out(db: Session, rule: CategorizationRule) -> RuleOut:
    out = RuleOut.model_validate(rule)
    cat = db.get(Category, rule.category_id)
    out.category_name = cat.name if cat else None
    out.match_count = count_matches(db, rule.household_id, rule)
    return out


def _get_rule(db: Session, household_id: uuid.UUID, rule_id: uuid.UUID) -> CategorizationRule:
    rule = db.get(CategorizationRule, rule_id)
    if rule is None or rule.household_id != household_id:
        raise HTTPException(404, "Rule not found")
    return rule


def _get_category(db: Session, household_id: uuid.UUID, category_id: uuid.UUID) -> Category:
    cat = db.get(Category, category_id)
    if cat is None or cat.household_id != household_id:
        raise HTTPException(404, "Category not found")
    return cat


# ---- Rules ------------------------------------------------------------------------


@router.get("/rules", response_model=list[RuleOut])
def list_rules(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    active_only: bool = Query(default=False),
) -> list[RuleOut]:
    stmt = select(CategorizationRule).where(CategorizationRule.household_id == user.household_id)
    if active_only:
        stmt = stmt.where(CategorizationRule.is_active.is_(True))
    rules = db.scalars(
        stmt.order_by(CategorizationRule.priority, CategorizationRule.created_at)
    ).all()
    return [_rule_out(db, r) for r in rules]


@router.post("/rules", response_model=RuleOut, status_code=201)
def create_rule(
    payload: RuleCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> RuleOut:
    enforce_csrf(request)
    _get_category(db, user.household_id, payload.category_id)
    pattern = normalize_text(payload.description_pattern)
    if not pattern:
        raise HTTPException(400, "A pattern with letters or numbers is required")
    duplicate = db.scalar(
        select(CategorizationRule).where(
            CategorizationRule.household_id == user.household_id,
            func.lower(CategorizationRule.description_pattern) == pattern,
        )
    )
    if duplicate is not None:
        raise HTTPException(409, f"A rule for '{pattern}' already exists")
    rule = CategorizationRule(
        household_id=user.household_id,
        description_pattern=pattern,
        category_id=payload.category_id,
        priority=payload.priority,
        is_active=payload.is_active,
        merchant_id=payload.merchant_id,
    )
    if payload.merchant_id is not None:
        merchant = db.get(Merchant, payload.merchant_id)
        if merchant is None or merchant.household_id != user.household_id:
            raise HTTPException(404, "Merchant not found")
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return _rule_out(db, rule)


@router.patch("/rules/{rule_id}", response_model=RuleOut)
def update_rule(
    rule_id: uuid.UUID,
    payload: RuleUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> RuleOut:
    enforce_csrf(request)
    rule = _get_rule(db, user.household_id, rule_id)
    changes = payload.model_dump(exclude_unset=True)
    if "category_id" in changes and changes["category_id"] is not None:
        _get_category(db, user.household_id, changes["category_id"])
    if "description_pattern" in changes and changes["description_pattern"] is not None:
        pattern = normalize_text(changes["description_pattern"])
        if not pattern:
            raise HTTPException(400, "A pattern with letters or numbers is required")
        changes["description_pattern"] = pattern
    for key, value in changes.items():
        setattr(rule, key, value)
    db.commit()
    db.refresh(rule)
    return _rule_out(db, rule)


@router.delete("/rules/{rule_id}", response_model=Message)
def delete_rule(
    rule_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    rule = _get_rule(db, user.household_id, rule_id)
    db.delete(rule)
    db.commit()
    return Message(detail="rule deleted")


@router.get("/rules/preview", response_model=RulePreviewResponse)
def preview_rule(
    pattern: str = Query(min_length=1, max_length=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> RulePreviewResponse:
    """What would a pattern catch? Shown while typing a new rule."""
    matches = transactions_for_pattern(db, user.household_id, pattern, limit=5)
    return RulePreviewResponse(
        pattern=normalize_text(pattern),
        matches=count_matches(
            db,
            user.household_id,
            CategorizationRule(description_pattern=normalize_text(pattern)),
        ),
        examples=[
            {
                "transaction_id": str(t.id),
                "posted_date": t.posted_date.isoformat(),
                "payee": t.payee or t.original_description or "",
                "amount": float(t.amount),
                "category_id": str(t.category_id) if t.category_id else None,
            }
            for t in matches
        ],
    )


@router.post("/rules/apply", response_model=RuleApplyResponse)
def apply_rules_to_existing(
    payload: RuleApplyRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> RuleApplyResponse:
    """Recategorize existing transactions with the current rules.

    `dry_run=true` (the default in the UI's first step) reports exactly what
    would change without writing anything.
    """
    enforce_csrf(request)
    result = apply_rules(
        db,
        user.household_id,
        rule_ids=payload.rule_ids,
        overwrite=payload.overwrite,
        dry_run=payload.dry_run,
    )
    return RuleApplyResponse(**result)


# ---- Merchants ---------------------------------------------------------------------


def _merchant_out(db: Session, merchant: Merchant) -> MerchantOut:
    out = MerchantOut.model_validate(merchant)
    cat = db.get(Category, merchant.default_category_id) if merchant.default_category_id else None
    out.category_name = cat.name if cat else None
    out.transaction_count = int(
        db.scalar(
            select(func.count(Transaction.id)).where(Transaction.merchant_id == merchant.id)
        )
        or 0
    )
    return out


@router.get("/merchants/manage", response_model=list[MerchantOut])
def list_merchants_for_management(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[MerchantOut]:
    stmt = select(Merchant).where(Merchant.household_id == user.household_id)
    if q:
        stmt = stmt.where(Merchant.normalized_name.contains(normalize_text(q)))
    merchants = db.scalars(stmt.order_by(Merchant.name).limit(limit)).all()
    return [_merchant_out(db, m) for m in merchants]


@router.post("/merchants", response_model=MerchantOut, status_code=201)
def create_merchant(
    payload: MerchantCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> MerchantOut:
    enforce_csrf(request)
    normalized = normalize_text(payload.name)
    if not normalized:
        raise HTTPException(400, "Merchant name must contain letters or numbers")
    existing = db.scalar(
        select(Merchant).where(
            Merchant.household_id == user.household_id,
            Merchant.normalized_name == normalized,
        )
    )
    if existing is not None:
        raise HTTPException(409, f"Merchant '{payload.name.strip()}' already exists")
    if payload.default_category_id is not None:
        _get_category(db, user.household_id, payload.default_category_id)
    merchant = Merchant(
        household_id=user.household_id,
        name=payload.name.strip()[:200],
        normalized_name=normalized,
        default_category_id=payload.default_category_id,
        exclude_from_reports=payload.exclude_from_reports,
    )
    db.add(merchant)
    db.commit()
    db.refresh(merchant)
    return _merchant_out(db, merchant)


@router.patch("/merchants/{merchant_id}", response_model=MerchantOut)
def update_merchant(
    merchant_id: uuid.UUID,
    payload: MerchantUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> MerchantOut:
    enforce_csrf(request)
    merchant = db.get(Merchant, merchant_id)
    if merchant is None or merchant.household_id != user.household_id:
        raise HTTPException(404, "Merchant not found")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("name"):
        normalized = normalize_text(changes["name"])
        if not normalized:
            raise HTTPException(400, "Merchant name must contain letters or numbers")
        clash = db.scalar(
            select(Merchant).where(
                Merchant.household_id == user.household_id,
                Merchant.normalized_name == normalized,
                Merchant.id != merchant.id,
            )
        )
        if clash is not None:
            raise HTTPException(409, f"Merchant '{changes['name'].strip()}' already exists")
        changes["name"] = changes["name"].strip()[:200]
        changes["normalized_name"] = normalized
    if changes.get("default_category_id"):
        _get_category(db, user.household_id, changes["default_category_id"])
    for key, value in changes.items():
        setattr(merchant, key, value)
    db.commit()
    db.refresh(merchant)
    return _merchant_out(db, merchant)


@router.delete("/merchants/{merchant_id}", response_model=Message)
def delete_merchant(
    merchant_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    """Delete a merchant. Transactions keep their payee text, just lose the link."""
    enforce_csrf(request)
    merchant = db.get(Merchant, merchant_id)
    if merchant is None or merchant.household_id != user.household_id:
        raise HTTPException(404, "Merchant not found")
    used = db.scalar(
        select(func.count(Transaction.id)).where(Transaction.merchant_id == merchant.id)
    )
    if used:
        raise HTTPException(
            409,
            f"{used} transaction(s) still reference this merchant; merge it or clear them first",
        )
    db.query(CategorizationRule).filter(CategorizationRule.merchant_id == merchant.id).update(
        {CategorizationRule.merchant_id: None}
    )
    db.delete(merchant)
    db.commit()
    return Message(detail="merchant deleted")
