"""Transactions: list, update, categorize, splits, delete."""

import uuid
from datetime import date as date_cls, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import User
from app.models.transactions import Category, Transaction, TransactionSplit
from app.schemas.common import Message
from app.schemas.transactions import (
    BulkCategoryRequest,
    BulkCategoryResponse,
    RefundCandidateOut,
    RefundLinkRequest,
    SplitCreate,
    TransactionOut,
    TransactionUpdate,
)
from app.imports.csv_import import normalize_text
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member

router = APIRouter(prefix="/transactions", tags=["transactions"])


def transaction_out(
    t: Transaction, split_count: int = 0, db: Session | None = None
) -> TransactionOut:
    out = TransactionOut.model_validate(t)
    out.merchant_name = t.merchant.name if t.merchant else None
    out.category_name = t.category.name if t.category else None
    out.split_count = split_count
    if db is not None and t.refund_of_id is not None:
        original = db.get(Transaction, t.refund_of_id)
        if original is not None:
            out.refund_of_amount = abs(float(original.amount))
            out.refund_of_date = original.posted_date
            out.refund_of_payee = (
                (original.merchant.name if original.merchant else None)
                or original.payee
                or original.original_description
            )
    return out


def _validate_refund_link(
    db: Session, household_id: uuid.UUID, refund: Transaction, expense_id: uuid.UUID
) -> Transaction:
    if refund.amount <= 0:
        raise HTTPException(422, "Only incoming transactions can be linked as refunds")
    expense = db.get(Transaction, expense_id)
    if expense is None or expense.household_id != household_id:
        raise HTTPException(404, "Expense not found")
    if expense.id == refund.id or expense.amount >= 0:
        raise HTTPException(422, "Refunds must link to an outgoing expense")
    if abs(float(expense.amount) + float(refund.amount)) > 0.01:
        raise HTTPException(422, "Refund amount must match the original charge")
    if expense.posted_date > refund.posted_date:
        raise HTTPException(422, "The original charge must be on or before the refund")
    already = db.scalar(
        select(Transaction).where(
            Transaction.household_id == household_id,
            Transaction.refund_of_id == expense.id,
            Transaction.id != refund.id,
        )
    )
    if already is not None:
        raise HTTPException(409, "That expense is already linked to another refund")
    return expense


def _matches_refund(refund: Transaction, expense: Transaction) -> bool:
    if refund.merchant_id and expense.merchant_id:
        return refund.merchant_id == expense.merchant_id
    a = normalize_text(refund.payee or refund.original_description or "").split()
    b = normalize_text(expense.payee or expense.original_description or "").split()
    return bool({t for t in a if len(t) > 2} & {t for t in b if len(t) > 2})


def _split_counts(db: Session, transaction_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not transaction_ids:
        return {}
    rows = db.execute(
        select(TransactionSplit.transaction_id, func.count(TransactionSplit.id))
        .where(TransactionSplit.transaction_id.in_(transaction_ids))
        .group_by(TransactionSplit.transaction_id)
    ).all()
    return {row[0]: int(row[1]) for row in rows}


@router.get("", response_model=list[TransactionOut])
def list_transactions(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    account_id: uuid.UUID | None = Query(default=None),
    category_id: uuid.UUID | None = Query(default=None),
    merchant_id: uuid.UUID | None = Query(default=None),
    include_transfers: bool = Query(default=False),
    uncategorized_only: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
) -> list[TransactionOut]:
    stmt = select(Transaction).where(Transaction.household_id == user.household_id)
    if start_date:
        stmt = stmt.where(Transaction.posted_date >= date_cls.fromisoformat(start_date))
    if end_date:
        stmt = stmt.where(Transaction.posted_date <= date_cls.fromisoformat(end_date))
    if account_id:
        stmt = stmt.where(Transaction.account_id == account_id)
    if category_id:
        stmt = stmt.where(Transaction.category_id == category_id)
    if merchant_id:
        stmt = stmt.where(Transaction.merchant_id == merchant_id)
    if not include_transfers:
        stmt = stmt.where(Transaction.is_transfer.is_(False))
    if uncategorized_only:
        stmt = stmt.where(Transaction.category_id.is_(None))
    rows = db.scalars(
        stmt.order_by(Transaction.posted_date.desc(), Transaction.created_at.desc())
        .offset(offset).limit(limit)
    ).all()
    counts = _split_counts(db, [r.id for r in rows])
    return [transaction_out(t, counts.get(t.id, 0), db) for t in rows]


@router.patch("/bulk-category", response_model=BulkCategoryResponse)
def bulk_set_category(
    payload: BulkCategoryRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> BulkCategoryResponse:
    """Categorize (or clear the category of) many transactions at once."""
    enforce_csrf(request)
    if payload.category_id is not None:
        cat = db.get(Category, payload.category_id)
        if cat is None or cat.household_id != user.household_id:
            raise HTTPException(404, "Category not found")
    rows = db.scalars(
        select(Transaction).where(
            Transaction.household_id == user.household_id,
            Transaction.id.in_(payload.transaction_ids),
        )
    ).all()
    if len(rows) != len(set(payload.transaction_ids)):
        raise HTTPException(404, "One or more transactions were not found")
    for txn in rows:
        txn.category_id = payload.category_id
        txn.category_source = "user" if payload.category_id else "none"
    db.commit()
    return BulkCategoryResponse(updated=len(rows), category_id=payload.category_id)


@router.patch("/{transaction_id}", response_model=TransactionOut)
def update_transaction(
    transaction_id: uuid.UUID,
    payload: TransactionUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> TransactionOut:
    enforce_csrf(request)
    txn = db.get(Transaction, transaction_id)
    if txn is None or txn.household_id != user.household_id:
        raise HTTPException(404, "Transaction not found")
    changes = payload.model_dump(exclude_unset=True)
    if "category_id" in changes:
        txn.category_id = changes.pop("category_id")
        txn.category_source = "user"
    if "refund_of_id" in changes:
        expense_id = changes.pop("refund_of_id")
        if expense_id is None:
            txn.refund_of_id = None
        else:
            expense = _validate_refund_link(db, user.household_id, txn, expense_id)
            txn.refund_of_id = expense.id
            if txn.category_id is None and expense.category_id is not None:
                txn.category_id = expense.category_id
                txn.category_source = "refund"
    for key, value in changes.items():
        setattr(txn, key, value)
    db.commit()
    return transaction_out(txn, db=db)


@router.post("/{transaction_id}/link-refund", response_model=TransactionOut)
def link_refund(
    transaction_id: uuid.UUID,
    payload: RefundLinkRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> TransactionOut:
    enforce_csrf(request)
    refund = db.get(Transaction, transaction_id)
    if refund is None or refund.household_id != user.household_id:
        raise HTTPException(404, "Transaction not found")
    expense = _validate_refund_link(db, user.household_id, refund, payload.expense_id)
    refund.refund_of_id = expense.id
    if refund.category_id is None and expense.category_id is not None:
        refund.category_id = expense.category_id
        refund.category_source = "refund"
    db.commit()
    return transaction_out(refund, db=db)


@router.get("/{transaction_id}/refund-candidates", response_model=list[RefundCandidateOut])
def refund_candidates(
    transaction_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[RefundCandidateOut]:
    refund = db.get(Transaction, transaction_id)
    if refund is None or refund.household_id != user.household_id:
        raise HTTPException(404, "Transaction not found")
    if refund.amount <= 0:
        return []
    start = refund.posted_date - timedelta(days=120)
    rows = db.scalars(
        select(Transaction)
        .where(
            Transaction.household_id == user.household_id,
            Transaction.id != refund.id,
            Transaction.amount < 0,
            Transaction.amount >= -(float(refund.amount) + 0.01),
            Transaction.amount <= -(float(refund.amount) - 0.01),
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.posted_date >= start,
            Transaction.posted_date <= refund.posted_date,
        )
        .order_by(Transaction.posted_date.desc())
        .limit(30)
    ).all()
    linked_ids = set()
    if rows:
        linked_ids = {
            row for row in db.scalars(
                select(Transaction.refund_of_id).where(
                    Transaction.household_id == user.household_id,
                    Transaction.refund_of_id.in_([r.id for r in rows]),
                    Transaction.id != refund.id,
                )
            ).all()
            if row is not None
        }
    matching = [r for r in rows if r.id not in linked_ids and _matches_refund(refund, r)]
    matching.sort(key=lambda r: r.posted_date, reverse=True)
    return [
        RefundCandidateOut(
            id=r.id,
            posted_date=r.posted_date,
            payee=r.payee or r.original_description,
            merchant_name=r.merchant.name if r.merchant else None,
            amount=abs(float(r.amount)),
            category_name=r.category.name if r.category else None,
        )
        for r in matching[:10]
    ]


@router.delete("/{transaction_id}", response_model=Message)
def delete_transaction(
    transaction_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    txn = db.get(Transaction, transaction_id)
    if txn is None or txn.household_id != user.household_id:
        raise HTTPException(404, "Transaction not found")
    db.query(TransactionSplit).filter(TransactionSplit.transaction_id == txn.id).delete()
    db.delete(txn)
    db.commit()
    return Message(detail="transaction deleted")


@router.delete("/{transaction_id}/splits", response_model=Message)
def clear_splits(
    transaction_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    """Remove every split and fall back to the parent category."""
    enforce_csrf(request)
    txn = db.get(Transaction, transaction_id)
    if txn is None or txn.household_id != user.household_id:
        raise HTTPException(404, "Transaction not found")
    db.query(TransactionSplit).filter(TransactionSplit.transaction_id == txn.id).delete()
    db.commit()
    return Message(detail="splits cleared")


@router.get("/{transaction_id}/splits", response_model=list[SplitCreate])
def get_splits(
    transaction_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[TransactionSplit]:
    txn = db.get(Transaction, transaction_id)
    if txn is None or txn.household_id != user.household_id:
        raise HTTPException(404, "Transaction not found")
    return list(db.scalars(select(TransactionSplit).where(TransactionSplit.transaction_id == txn.id)).all())


@router.put("/{transaction_id}/splits", response_model=Message)
def set_splits(
    transaction_id: uuid.UUID,
    splits: list[SplitCreate],
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    txn = db.get(Transaction, transaction_id)
    if txn is None or txn.household_id != user.household_id:
        raise HTTPException(404, "Transaction not found")
    total = sum(s.amount for s in splits)
    if abs(total - float(txn.amount)) > 0.01:
        raise HTTPException(400, f"Splits must sum to the transaction amount ({txn.amount})")
    db.query(TransactionSplit).filter(TransactionSplit.transaction_id == txn.id).delete()
    for s in splits:
        db.add(TransactionSplit(
            transaction_id=txn.id, category_id=s.category_id, amount=s.amount, notes=s.notes
        ))
    db.commit()
    return Message(detail="splits saved")
