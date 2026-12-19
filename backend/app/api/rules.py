"""Categorization rules and merchant management."""

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.imports.csv_import import normalize_text
from app.models.accounts import FinancialAccount
from app.models.entities import User
from app.models.transactions import (
    CategorizationRule,
    Category,
    Merchant,
    Transaction,
    TransactionSplit,
)
from app.schemas.common import Message
from app.schemas.rules import (
    MerchantAccountSummary,
    MerchantAssignmentResult,
    MerchantBulkCategorizeRequest,
    MerchantBulkCategorizeResponse,
    MerchantCategorizeRequest,
    MerchantCategorizeResponse,
    MerchantCreate,
    MerchantDescriptorSummary,
    MerchantDetailOut,
    MerchantOut,
    MerchantUpdate,
    RuleApplyRequest,
    RuleApplyResponse,
    RuleCreate,
    RuleOut,
    RulePreviewResponse,
    RuleTranslateRequest,
    RuleTranslateResponse,
    RuleUpdate,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.rules import (
    apply_rules,
    count_matches,
    transactions_for_pattern,
    translate_rule,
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


@router.post("/rules/translate", response_model=RuleTranslateResponse)
async def translate_rule_description(
    payload: RuleTranslateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> RuleTranslateResponse:
    """Turn a plain-English rule into a pattern and preview its real matches."""
    enforce_csrf(request)
    result = await translate_rule(
        db,
        user.household_id,
        description=payload.description,
        category_id=payload.category_id,
    )
    return RuleTranslateResponse(**result)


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
        db.scalar(select(func.count(Transaction.id)).where(Transaction.merchant_id == merchant.id))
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


def _merchant_detail(
    db: Session, merchant: Merchant, start_date: date | None, end_date: date | None
) -> MerchantDetailOut:
    """Merchant facts for the drill-down sheet.

    ``transaction_count``/``category_name`` come from the management row (all
    time); everything else describes the requested window so the sheet can say
    "this is what the bank lines actually were".
    """
    detail = MerchantDetailOut.model_validate(_merchant_out(db, merchant))

    window = [Transaction.merchant_id == merchant.id]
    in_period = list(window)
    if start_date is not None:
        in_period.append(Transaction.posted_date >= start_date)
    if end_date is not None:
        in_period.append(Transaction.posted_date <= end_date)

    detail.first_seen, detail.last_seen = db.execute(
        select(func.min(Transaction.posted_date), func.max(Transaction.posted_date)).where(*window)
    ).one()

    count, total, uncategorized = db.execute(
        select(
            func.count(Transaction.id),
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0),
            func.coalesce(func.sum(case((Transaction.category_id.is_(None), 1), else_=0)), 0),
        ).where(*in_period)
    ).one()
    detail.period_transactions = int(count or 0)
    detail.period_total = float(total or 0)
    detail.uncategorized_transactions = int(uncategorized or 0)

    account_rows = db.execute(
        select(
            FinancialAccount.id,
            FinancialAccount.name,
            func.count(Transaction.id),
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0),
        )
        .join(FinancialAccount, FinancialAccount.id == Transaction.account_id)
        .where(*in_period)
        .group_by(FinancialAccount.id, FinancialAccount.name)
        .order_by(func.count(Transaction.id).desc())
    ).all()
    detail.accounts = [
        MerchantAccountSummary(
            id=row[0], name=row[1], transaction_count=int(row[2]), total=float(row[3])
        )
        for row in account_rows
    ]

    descriptor = func.coalesce(Transaction.original_description, Transaction.payee, "—")
    descriptor_rows = db.execute(
        select(descriptor, func.count(Transaction.id), func.max(Transaction.posted_date))
        .where(*in_period)
        .group_by(descriptor)
        .order_by(func.count(Transaction.id).desc())
        .limit(6)
    ).all()
    detail.descriptors = [
        MerchantDescriptorSummary(text=str(row[0]), transaction_count=int(row[1]), last_seen=row[2])
        for row in descriptor_rows
    ]
    return detail


@router.get("/merchants/{merchant_id}", response_model=MerchantDetailOut)
def get_merchant(
    merchant_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
) -> MerchantDetailOut:
    merchant = db.get(Merchant, merchant_id)
    if merchant is None or merchant.household_id != user.household_id:
        raise HTTPException(404, "Merchant not found")
    return _merchant_detail(db, merchant, start_date, end_date)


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


@router.post("/merchants/{merchant_id}/categorize", response_model=MerchantCategorizeResponse)
def categorize_merchant(
    merchant_id: uuid.UUID,
    payload: MerchantCategorizeRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> MerchantCategorizeResponse:
    """Set the merchant default and optionally recategorize its transactions.

    The merchant default drives future imports. With ``apply_existing`` the
    transactions in the requested window are fixed too, so a user can repair
    the period they are looking at in one step.
    """
    enforce_csrf(request)
    merchant = db.get(Merchant, merchant_id)
    if merchant is None or merchant.household_id != user.household_id:
        raise HTTPException(404, "Merchant not found")
    if payload.category_id is not None:
        _get_category(db, user.household_id, payload.category_id)

    merchant.default_category_id = payload.category_id
    updated = 0
    skipped = 0
    if payload.apply_existing:
        stmt = select(Transaction).where(
            Transaction.household_id == user.household_id,
            Transaction.merchant_id == merchant.id,
        )
        if payload.start_date is not None:
            stmt = stmt.where(Transaction.posted_date >= payload.start_date)
        if payload.end_date is not None:
            stmt = stmt.where(Transaction.posted_date <= payload.end_date)
        txns = db.scalars(stmt).all()
        split_ids: set[uuid.UUID] = set()
        if txns:
            split_ids = set(
                db.scalars(
                    select(TransactionSplit.transaction_id).where(
                        TransactionSplit.transaction_id.in_([t.id for t in txns])
                    )
                ).all()
            )
        for txn in txns:
            # Transfers and split transactions have their own allocation logic;
            # overwriting their category would silently change those reports.
            if txn.is_transfer or txn.id in split_ids:
                skipped += 1
                continue
            txn.category_id = payload.category_id
            txn.category_source = "user" if payload.category_id else "none"
            updated += 1

    db.commit()
    db.refresh(merchant)
    return MerchantCategorizeResponse(
        merchant=_merchant_out(db, merchant),
        updated_transactions=updated,
        skipped_transactions=skipped,
    )


@router.post("/merchants/bulk-categorize", response_model=MerchantBulkCategorizeResponse)
def bulk_categorize(
    payload: MerchantBulkCategorizeRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> MerchantBulkCategorizeResponse:
    """Save many wizard decisions at once.

    Each assignment sets a merchant default (so future imports are categorised
    the same way) and, with ``apply_existing``, repairs the transactions in the
    window. Payee-only groups — spending with no merchant row — are matched on
    the raw payee text instead.
    """
    enforce_csrf(request)
    results: list[MerchantAssignmentResult] = []
    updated_total = 0
    skipped_total = 0
    merchants_updated = 0

    for assignment in payload.assignments:
        merchant: Merchant | None = None
        if assignment.merchant_id is not None:
            merchant = db.get(Merchant, assignment.merchant_id)
            if merchant is None or merchant.household_id != user.household_id:
                raise HTTPException(404, "Merchant not found")
            if assignment.category_id is not None:
                _get_category(db, user.household_id, assignment.category_id)
            merchant.default_category_id = assignment.category_id
            base = select(Transaction).where(
                Transaction.household_id == user.household_id,
                Transaction.merchant_id == merchant.id,
            )
        else:
            if assignment.category_id is not None:
                _get_category(db, user.household_id, assignment.category_id)
            payee = (assignment.payee or "").strip()
            if not payee:
                raise HTTPException(400, "A payee name is required when no merchant is given")
            base = select(Transaction).where(
                Transaction.household_id == user.household_id,
                Transaction.merchant_id.is_(None),
                # The queue names a bare payee after its payee text, and falls
                # back to the raw description when the import carried no payee.
                or_(Transaction.payee == payee, Transaction.original_description == payee),
            )

        updated = 0
        skipped = 0
        if payload.apply_existing:
            stmt = base
            if payload.start_date is not None:
                stmt = stmt.where(Transaction.posted_date >= payload.start_date)
            if payload.end_date is not None:
                stmt = stmt.where(Transaction.posted_date <= payload.end_date)
            txns = list(db.scalars(stmt).all())
            split_ids: set[uuid.UUID] = set()
            if txns:
                split_ids = set(
                    db.scalars(
                        select(TransactionSplit.transaction_id).where(
                            TransactionSplit.transaction_id.in_([t.id for t in txns])
                        )
                    ).all()
                )
            for txn in txns:
                # Transfers and splits carry their own allocation; overwriting
                # their category would silently change the reports.
                if txn.is_transfer or txn.id in split_ids:
                    skipped += 1
                    continue
                txn.category_id = assignment.category_id
                txn.category_source = "user" if assignment.category_id else "none"
                updated += 1

        if merchant is not None:
            merchants_updated += 1
        updated_total += updated
        skipped_total += skipped
        results.append(
            MerchantAssignmentResult(
                merchant_id=assignment.merchant_id,
                payee=None if merchant is not None else assignment.payee,
                updated_transactions=updated,
                skipped_transactions=skipped,
            )
        )

    db.commit()
    return MerchantBulkCategorizeResponse(
        merchants_updated=merchants_updated,
        updated_transactions=updated_total,
        skipped_transactions=skipped_total,
        results=results,
    )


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
