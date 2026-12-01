"""Accounts, institutions, categories, merchants, and balance snapshots."""

import uuid
from datetime import date
from datetime import timedelta as _timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import User
from app.models.transactions import Category, Merchant
from app.schemas.accounts import (
    AccountCreate,
    AccountOut,
    AccountUpdate,
    CategoryCreate,
    CategoryOut,
    CategoryUpdate,
    InstitutionCreate,
    InstitutionOut,
    InstitutionUpdate,
    MerchantOut,
    SnapshotBackfillRequest,
    SnapshotBackfillResponse,
    SnapshotCreate,
    SnapshotOut,
)
from app.schemas.common import Message
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.snapshots import backfill_daily_snapshots

router = APIRouter(tags=["accounts"])


def _mask(last4: str | None, name: str) -> str:
    if last4:
        return f"{name} •••{last4}"
    return name


def account_out(a: FinancialAccount) -> AccountOut:
    out = AccountOut.model_validate(a)
    out.masked_number = _mask(a.account_number_last4, a.name)
    out.institution_name = a.institution.name if a.institution else None
    return out


# ---- Accounts ----------------------------------------------------------------

@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[AccountOut]:
    rows = db.scalars(
        select(FinancialAccount)
        .where(FinancialAccount.household_id == user.household_id)
        .order_by(FinancialAccount.is_active.desc(), FinancialAccount.name)
    ).all()
    return [account_out(a) for a in rows]


def _normalize_liability_balance(account_type: str, balance: float | None) -> float | None:
    """Enforce the canonical sign convention on write.

    Users enter "amount owed" as a positive number for credit cards, loans,
    and mortgages; the canonical store keeps liabilities negative. A
    negative liability value (credit balance) is kept as-is.
    """
    if balance is None:
        return None
    if account_type in {"credit_card", "loan", "mortgage", "other_liability"} and balance > 0:
        return -balance
    return balance


def _flip_balance_for_type_change(account_type: str, balance: float) -> float:
    """When an account's type changes, flip the stored balance to match the
    new type's polarity: liabilities hold amounts owed (negative), assets
    hold amounts owned (positive)."""
    is_liability = account_type in {"credit_card", "loan", "mortgage", "other_liability"}
    if is_liability and balance > 0:
        return -balance
    if not is_liability and balance < 0:
        return -balance
    return balance


@router.post("/accounts", response_model=AccountOut, status_code=201)
def create_account(
    payload: AccountCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> AccountOut:
    enforce_csrf(request)
    data = payload.model_dump()
    data["current_balance"] = _normalize_liability_balance(data["type"], data["current_balance"])
    acct = FinancialAccount(household_id=user.household_id, **data)
    db.add(acct)
    db.commit()
    return account_out(acct)


@router.patch("/accounts/{account_id}", response_model=AccountOut)
def update_account(
    account_id: uuid.UUID,
    payload: AccountUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> AccountOut:
    enforce_csrf(request)
    acct = db.get(FinancialAccount, account_id)
    if acct is None or acct.household_id != user.household_id:
        raise HTTPException(404, "Account not found")
    changes = payload.model_dump(exclude_unset=True)
    new_type = changes.get("type", acct.type)
    for key, value in changes.items():
        if key == "current_balance":
            value = _normalize_liability_balance(new_type, value)
        setattr(acct, key, value)
    # If the type itself changed, re-normalize the stored balance sign to
    # stay consistent with the canonical convention.
    if "type" in changes and acct.current_balance is not None:
        acct.current_balance = _flip_balance_for_type_change(new_type, float(acct.current_balance))
    db.commit()
    return account_out(acct)


@router.delete("/accounts/{account_id}", response_model=Message)
def delete_account(
    account_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    acct = db.get(FinancialAccount, account_id)
    if acct is None or acct.household_id != user.household_id:
        raise HTTPException(404, "Account not found")
    from app.models.transactions import Transaction

    if db.scalar(select(Transaction.id).where(Transaction.account_id == acct.id).limit(1)):
        raise HTTPException(409, "Account has transactions; deactivate it instead of deleting")
    db.delete(acct)
    db.commit()
    return Message(detail="account deleted")


# ---- Institutions --------------------------------------------------------------

@router.get("/institutions", response_model=list[InstitutionOut])
def list_institutions(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[InstitutionOut]:
    return list(db.scalars(
        select(Institution).where(Institution.household_id == user.household_id).order_by(Institution.name)
    ).all())


@router.post("/institutions", response_model=InstitutionOut, status_code=201)
def create_institution(
    payload: InstitutionCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> InstitutionOut:
    enforce_csrf(request)
    inst = Institution(household_id=user.household_id, **payload.model_dump())
    db.add(inst)
    db.commit()
    return InstitutionOut.model_validate(inst)


@router.patch("/institutions/{institution_id}", response_model=InstitutionOut)
def update_institution(
    institution_id: uuid.UUID,
    payload: InstitutionUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> InstitutionOut:
    """Rename an institution (e.g. a connector named after one of its banks)."""
    enforce_csrf(request)
    inst = db.get(Institution, institution_id)
    if inst is None or inst.household_id != user.household_id:
        raise HTTPException(404, "Institution not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(inst, key, value)
    db.commit()
    return InstitutionOut.model_validate(inst)


# ---- Categories -----------------------------------------------------------------

@router.get("/categories", response_model=list[CategoryOut])
def list_categories(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[CategoryOut]:
    return list(db.scalars(
        select(Category)
        .where(Category.household_id == user.household_id)
        .order_by(Category.kind, Category.name)
    ).all())


@router.post("/categories", response_model=CategoryOut, status_code=201)
def create_category(
    payload: CategoryCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> CategoryOut:
    enforce_csrf(request)
    cat = Category(household_id=user.household_id, **payload.model_dump())
    db.add(cat)
    db.commit()
    return CategoryOut.model_validate(cat)


@router.patch("/categories/{category_id}", response_model=CategoryOut)
def update_category(
    category_id: uuid.UUID,
    payload: CategoryUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> CategoryOut:
    enforce_csrf(request)
    cat = db.get(Category, category_id)
    if cat is None or cat.household_id != user.household_id:
        raise HTTPException(404, "Category not found")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(cat, key, value)
    db.commit()
    return CategoryOut.model_validate(cat)


@router.delete("/categories/{category_id}", response_model=Message)
def delete_category(
    category_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    cat = db.get(Category, category_id)
    if cat is None or cat.household_id != user.household_id:
        raise HTTPException(404, "Category not found")
    from app.models.transactions import Transaction

    if db.scalar(select(Transaction.id).where(Transaction.category_id == cat.id).limit(1)):
        raise HTTPException(409, "Category is in use; merge or recategorize first")
    db.delete(cat)
    db.commit()
    return Message(detail="category deleted")


# ---- Merchants --------------------------------------------------------------------

@router.get("/merchants", response_model=list[MerchantOut])
def list_merchants(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    q: str | None = Query(default=None),
) -> list[MerchantOut]:
    stmt = select(Merchant).where(Merchant.household_id == user.household_id).order_by(Merchant.name)
    if q:
        stmt = stmt.where(Merchant.normalized_name.contains(q.lower()))
    return list(db.scalars(stmt.limit(50)).all())


# ---- Balance snapshots --------------------------------------------------------------


@router.post("/accounts/snapshots/backfill", response_model=SnapshotBackfillResponse)
def backfill_snapshots(
    payload: SnapshotBackfillRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> SnapshotBackfillResponse:
    """Build daily balance snapshots from transaction history.

    Idempotent — existing snapshots are never overwritten. This is what gives
    CSV-imported households a net-worth history without a connected bank.
    """
    enforce_csrf(request)
    end = payload.end or date.today()
    start = payload.start or (end - _timedelta(days=max(1, payload.days) - 1))
    summary = backfill_daily_snapshots(
        db, user.household_id, start=start, end=end, days=payload.days
    )
    return SnapshotBackfillResponse(**summary)

@router.get("/accounts/{account_id}/snapshots", response_model=list[SnapshotOut])
def list_snapshots(
    account_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    start: date | None = None,
    end: date | None = None,
) -> list[SnapshotOut]:
    acct = db.get(FinancialAccount, account_id)
    if acct is None or acct.household_id != user.household_id:
        raise HTTPException(404, "Account not found")
    stmt = select(AccountBalanceSnapshot).where(AccountBalanceSnapshot.account_id == account_id)
    if start:
        stmt = stmt.where(AccountBalanceSnapshot.as_of_date >= start)
    if end:
        stmt = stmt.where(AccountBalanceSnapshot.as_of_date <= end)
    return list(db.scalars(stmt.order_by(AccountBalanceSnapshot.as_of_date)).all())


@router.post("/accounts/{account_id}/snapshots", response_model=SnapshotOut, status_code=201)
def add_snapshot(
    account_id: uuid.UUID,
    payload: SnapshotCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> SnapshotOut:
    enforce_csrf(request)
    acct = db.get(FinancialAccount, account_id)
    if acct is None or acct.household_id != user.household_id:
        raise HTTPException(404, "Account not found")
    snap = AccountBalanceSnapshot(
        account_id=account_id,
        as_of_date=payload.as_of_date,
        balance=payload.balance,
        source=payload.source,
    )
    db.add(snap)
    # Keep the current_balance fresh when this is the newest snapshot.
    if payload.as_of_date >= date.today():
        acct.current_balance = payload.balance
    db.commit()
    return SnapshotOut.model_validate(snap)
