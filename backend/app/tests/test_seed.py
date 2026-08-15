"""Seed data integrity and idempotency."""

from sqlalchemy import func, select

from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household, User
from app.models.investments import InvestmentHoldingSnapshot, InvestmentTransaction
from app.models.transactions import Category, Merchant, RecurringTransactionRule, Transaction
from app.seed import seed


def test_seed_creates_expected_shape(seeded_db):
    db = seeded_db
    assert db.scalar(select(func.count()).select_from(Household)) == 1
    assert db.scalar(select(func.count()).select_from(User)) == 1
    assert db.scalar(select(func.count()).select_from(FinancialAccount)) == 4

    # Account types cover the required demo set.
    types = {t for (t,) in db.execute(select(FinancialAccount.type)).all()}
    assert {"checking", "savings", "credit_card", "brokerage"} <= types

    # Transactions span >= 12 months.
    txn_count = db.scalar(select(func.count()).select_from(Transaction))
    assert txn_count > 350
    oldest = db.scalar(select(func.min(Transaction.posted_date)))
    newest = db.scalar(select(func.max(Transaction.posted_date)))
    assert (newest.year * 12 + newest.month) - (oldest.year * 12 + oldest.month) >= 11

    # Transfers exist, are flagged, and net to zero (they are paired).
    transfers = db.scalar(
        select(func.count()).select_from(Transaction).where(Transaction.is_transfer.is_(True))
    )
    assert transfers >= 20
    transfer_sum = db.scalar(
        select(func.sum(Transaction.amount)).where(Transaction.is_transfer.is_(True))
    )
    assert transfer_sum is not None and abs(float(transfer_sum)) < 0.01

    # Income and expenses both present.
    income = db.scalar(select(func.sum(Transaction.amount)).where(Transaction.amount > 0,
                                                                  Transaction.is_transfer.is_(False)))
    expenses = db.scalar(select(func.sum(Transaction.amount)).where(Transaction.amount < 0,
                                                                    Transaction.is_transfer.is_(False)))
    assert income and income > 0
    assert expenses and expenses < 0

    # Balance snapshots for every account.
    assert db.scalar(select(func.count()).select_from(AccountBalanceSnapshot)) >= 40
    # Investment data.
    assert db.scalar(select(func.count()).select_from(InvestmentHoldingSnapshot)) >= 30
    assert db.scalar(select(func.count()).select_from(InvestmentTransaction)) >= 12
    # Categories with essential flags.
    assert db.scalar(select(func.count()).select_from(Category).where(Category.is_essential.is_(True))) >= 4
    # Recurring rules.
    assert db.scalar(select(func.count()).select_from(RecurringTransactionRule)) >= 8
    # Merchants.
    assert db.scalar(select(func.count()).select_from(Merchant)) >= 15


def test_seed_is_idempotent(seeded_db):
    db = seeded_db
    before = db.scalar(select(func.count()).select_from(Transaction))
    assert seed(db) is False  # second run is a no-op
    assert db.scalar(select(func.count()).select_from(Transaction)) == before


def test_seed_sign_conventions(seeded_db):
    db = seeded_db
    # Credit card snapshot balances must be negative (liability).
    cc_balances = db.execute(
        select(AccountBalanceSnapshot.balance)
        .join(FinancialAccount, AccountBalanceSnapshot.account_id == FinancialAccount.id)
        .where(FinancialAccount.type == "credit_card")
    ).scalars().all()
    assert cc_balances and all(b < 0 for b in cc_balances)

    # Transfer pairs exist and are balanced.
    transfer_count = db.scalar(
        select(func.count()).select_from(Transaction).where(Transaction.is_transfer.is_(True))
    )
    assert transfer_count and transfer_count >= 20
