"""Transactions: list, update, categorize, splits, delete."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import User
from app.models.transactions import Transaction, TransactionSplit
from app.schemas.common import Message
from app.schemas.transactions import (
    SplitCreate,
    TransactionOut,
    TransactionUpdate,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member

router = APIRouter(prefix="/transactions", tags=["transactions"])


def transaction_out(t: Transaction) -> TransactionOut:
    out = TransactionOut.model_validate(t)
    out.merchant_name = t.merchant.name if t.merchant else None
    out.category_name = t.category.name if t.category else None
    return out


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
    rows = db.scalars(
        stmt.order_by(Transaction.posted_date.desc(), Transaction.created_at.desc())
        .offset(offset).limit(limit)
    ).all()
    return [transaction_out(t) for t in rows]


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
