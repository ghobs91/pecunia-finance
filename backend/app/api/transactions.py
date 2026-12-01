"""Transactions: list, update, categorize, splits, delete."""

import uuid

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
    SplitCreate,
    TransactionOut,
    TransactionUpdate,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member

router = APIRouter(prefix="/transactions", tags=["transactions"])


def transaction_out(t: Transaction, split_count: int = 0) -> TransactionOut:
    out = TransactionOut.model_validate(t)
    out.merchant_name = t.merchant.name if t.merchant else None
    out.category_name = t.category.name if t.category else None
    out.split_count = split_count
    return out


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
    from datetime import date as date_cls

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
    return [transaction_out(t, counts.get(t.id, 0)) for t in rows]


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
    for key, value in changes.items():
        setattr(txn, key, value)
    db.commit()
    return transaction_out(txn)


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
