"""Income and transfer recognition: deterministic, re-runnable, reversible."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.models.accounts import FinancialAccount
from app.models.entities import Household, User
from app.models.transactions import Category, Transaction
from app.services.recognition import (
    detect_internal_transfers,
    income_categories,
    recognize_household,
    recognize_income,
)


def _household(db) -> Household:
    hh = Household(name="Recognition Test", currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh, name, type_) -> FinancialAccount:
    account = FinancialAccount(household_id=hh.id, name=name, type=type_)
    db.add(account)
    db.flush()
    return account


def _income_category(db, hh, name) -> Category:
    category = Category(household_id=hh.id, name=name, kind="income")
    db.add(category)
    db.flush()
    return category


def _txn(
    db,
    hh,
    account,
    day: date,
    amount,
    *,
    payee: str | None = None,
    description: str | None = None,
    category: Category | None = None,
    category_source: str = "none",
    transfer: bool = False,
    status: str = "posted",
) -> Transaction:
    txn = Transaction(
        household_id=hh.id,
        account_id=account.id,
        posted_date=day,
        amount=Decimal(str(amount)),
        payee=payee,
        original_description=description,
        category_id=category.id if category else None,
        category_source=category_source,
        is_transfer=transfer,
        status=status,
    )
    db.add(txn)
    db.flush()
    return txn


def test_payroll_ach_credit_is_categorized_as_salary(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    salary = _income_category(db, hh, "Salary")

    txn = _txn(
        db,
        hh,
        checking,
        date(2026, 10, 2),
        4532.11,
        payee="Payroll Greater Long Isl",
        description="PAYROLL GREATER LONG ISL ACH CREDIT",
    )

    assert recognize_income(db, household_id=hh.id, transactions=[txn]) == 1
    assert txn.category_id == salary.id
    assert txn.category_source == "system"


def test_direct_deposit_matches_salary_category(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    salary = _income_category(db, hh, "Salary")

    txn = _txn(db, hh, checking, date(2026, 9, 18), 3200, description="DIRECT DEP ACME CORP")

    recognize_income(db, household_id=hh.id, transactions=[txn])
    assert txn.category_id == salary.id


def test_interest_and_dividends_patterns(db):
    hh = _household(db)
    savings = _account(db, hh, "HYSA", "savings")
    interest = _income_category(db, hh, "Interest & Dividends")

    paid = _txn(db, hh, savings, date(2026, 10, 31), 128.51, description="Interest Paid")
    div = _txn(db, hh, savings, date(2026, 10, 31), 9.75, description="VANGUARD DIVIDEND")

    recognize_income(db, household_id=hh.id, transactions=[paid, div])
    assert paid.category_id == interest.id
    assert div.category_id == interest.id


def test_income_recognition_never_overrides_user_choice(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    _income_category(db, hh, "Salary")
    gift = Category(household_id=hh.id, name="Gifts", kind="income")
    db.add(gift)
    db.flush()

    txn = _txn(
        db,
        hh,
        checking,
        date(2026, 10, 2),
        500,
        description="PAYROLL BONUS",
        category=gift,
        category_source="user",
    )

    assert recognize_income(db, household_id=hh.id, transactions=[txn]) == 0
    assert txn.category_id == gift.id
    assert txn.category_source == "user"


def test_income_recognition_skips_expenses_and_transfers(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    _income_category(db, hh, "Salary")

    expense = _txn(db, hh, checking, date(2026, 10, 3), -42.10, description="PAYROLL TAX")
    transfer = _txn(db, hh, checking, date(2026, 10, 4), 900, description="PAYROLL", transfer=True)

    assert recognize_income(db, household_id=hh.id, transactions=[expense, transfer]) == 0
    assert expense.category_id is None
    assert transfer.category_id is None


def test_missing_income_category_is_left_uncategorised(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    txn = _txn(db, hh, checking, date(2026, 10, 2), 3000, description="PAYROLL")

    assert recognize_income(db, household_id=hh.id, transactions=[txn]) == 0
    assert txn.category_id is None


def test_credit_card_payment_received_is_a_transfer_not_income(db):
    hh = _household(db)
    card = _account(db, hh, "Sapphire", "credit_card")
    payment = _txn(
        db, hh, card, date(2026, 10, 12), 5177.07, description="Payment Thank You-Mobile"
    )

    summary = recognize_household(db, household_id=hh.id)
    assert summary["liability_credits"] == 1
    assert payment.is_transfer is True


def test_card_refund_is_not_flagged_as_transfer(db):
    hh = _household(db)
    card = _account(db, hh, "Sapphire", "credit_card")
    refund = _txn(
        db, hh, card, date(2026, 10, 20), 89.99, payee="AMAZON", description="AMAZON REFUND"
    )

    recognize_household(db, household_id=hh.id)
    assert refund.is_transfer is False


def test_merchant_credit_on_a_card_is_not_a_payment(db):
    """A positive card row from a merchant is a refund, whatever the wording.

    Observed in real data: ``Oath Animal Hospital +1020.84`` and
    ``PAYPAL *MICROSOFT +24.43``. Treating those as payments would hide a
    refund that has to offset the original purchase.
    """
    hh = _household(db)
    card = _account(db, hh, "Sapphire", "credit_card")
    vet = _txn(
        db,
        hh,
        card,
        date(2026, 11, 15),
        1020.84,
        payee="Oath Animal Hospital",
        description="OATH ANIMAL HOSPITAL",
    )
    software = _txn(
        db, hh, card, date(2026, 11, 22), 24.43, payee="Microsoft", description="PAYPAL *MICROSOFT"
    )

    summary = recognize_household(db, household_id=hh.id)
    assert summary["liability_credits"] == 0
    assert vet.is_transfer is False
    assert software.is_transfer is False


def test_card_payment_description_is_flagged_without_a_counter_leg(db):
    hh = _household(db)
    card = _account(db, hh, "Sapphire", "credit_card")
    payment = _txn(
        db,
        hh,
        card,
        date(2026, 11, 15),
        5177.57,
        payee="Payment",
        description="Payment Thank You-Mobile",
    )

    summary = recognize_household(db, household_id=hh.id)
    assert summary["liability_credits"] == 1
    assert payment.is_transfer is True


def test_hysa_interest_payment_is_income(db):
    hh = _household(db)
    savings = _account(db, hh, "PNC High Yield Savings", "savings")
    interest = _income_category(db, hh, "Interest & Dividends")
    _txn(
        db,
        hh,
        savings,
        date(2026, 11, 1),
        260.46,
        payee="Interest Payment",
        description="INTEREST PAYMENT",
    )

    summary = recognize_household(db, household_id=hh.id)
    assert summary["income_categorized"] == 1
    txn = db.query(Transaction).one()
    assert txn.category_id == interest.id


def test_mortgage_payment_and_credit_pair_are_flagged(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    mortgage = _account(db, hh, "Mortgage Loan", "mortgage")

    out = _txn(
        db, hh, checking, date(2026, 11, 1), -7146.57, payee="Shellpoint", description="XPAY"
    )
    into = _txn(db, hh, mortgage, date(2026, 11, 3), 7146.57, description="Regular Payment")

    summary = recognize_household(db, household_id=hh.id)
    assert summary["pairs_flagged"] == 1
    assert out.is_transfer is True
    assert into.is_transfer is True


def test_brokerage_contribution_pair_is_flagged(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    brokerage = _account(db, hh, "Vanguard Brokerage", "brokerage")

    out = _txn(db, hh, checking, date(2026, 10, 24), -2000, payee="Vanguard")
    into = _txn(db, hh, brokerage, date(2026, 10, 25), 2000, payee="Cash")

    recognize_household(db, household_id=hh.id)
    assert out.is_transfer is True
    assert into.is_transfer is True


def test_unpaired_transfer_out_is_left_alone(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    _txn(db, hh, checking, date(2026, 10, 24), -2000, payee="Vanguard")

    assert detect_internal_transfers(db, household_id=hh.id) == 0


def test_pair_outside_window_is_not_matched(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    savings = _account(db, hh, "HYSA", "savings")

    out = _txn(db, hh, checking, date(2026, 10, 1), -5000)
    into = _txn(db, hh, savings, date(2026, 10, 20), 5000)

    assert detect_internal_transfers(db, household_id=hh.id) == 0
    assert out.is_transfer is False
    assert into.is_transfer is False


def test_ambiguous_pair_is_skipped(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    savings = _account(db, hh, "HYSA", "savings")
    other = _account(db, hh, "Savings 2", "savings")

    _txn(db, hh, checking, date(2026, 10, 1), -5000)
    _txn(db, hh, savings, date(2026, 10, 2), 5000)
    _txn(db, hh, other, date(2026, 10, 3), 5000)

    assert detect_internal_transfers(db, household_id=hh.id) == 0


def test_same_account_amount_is_never_a_pair(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    _txn(db, hh, checking, date(2026, 10, 1), -5000)
    _txn(db, hh, checking, date(2026, 10, 2), 5000)

    assert detect_internal_transfers(db, household_id=hh.id) == 0


def test_payroll_deposit_never_pairs_with_an_expense(db):
    """A rent payment must not be cancelled out by an equal-size paycheck."""
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    savings = _account(db, hh, "HYSA", "savings")
    _income_category(db, hh, "Salary")

    rent = _txn(db, hh, checking, date(2026, 10, 1), -5300.65, payee="Landlord")
    payroll = _txn(db, hh, savings, date(2026, 10, 2), 5300.65, description="PAYROLL ACH CREDIT")

    detect_internal_transfers(db, household_id=hh.id)
    assert rent.is_transfer is False
    assert payroll.is_transfer is False


def test_pending_transactions_are_not_paired(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    savings = _account(db, hh, "HYSA", "savings")

    _txn(db, hh, checking, date(2026, 10, 1), -800)
    _txn(db, hh, savings, date(2026, 10, 1), 800, status="pending")

    assert detect_internal_transfers(db, household_id=hh.id) == 0


def test_recognition_is_idempotent(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Sapphire", "credit_card")
    _income_category(db, hh, "Salary")

    _txn(db, hh, checking, date(2026, 10, 2), 4532.11, description="PAYROLL ACH CREDIT")
    _txn(db, hh, checking, date(2026, 10, 12), -5177.07, payee="Chase Credit Card")
    _txn(db, hh, card, date(2026, 10, 14), 5177.07, description="Payment Thank You")

    first = recognize_household(db, household_id=hh.id)
    second = recognize_household(db, household_id=hh.id)

    assert first["income_categorized"] == 1
    assert first["pairs_flagged"] == 1
    # Second pass has nothing left to change: recognition is idempotent.
    assert second["income_categorized"] == 0
    assert second["pairs_flagged"] == 0
    assert second["liability_credits"] == 0


def test_since_window_limits_the_sweep(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    _income_category(db, hh, "Salary")

    old = _txn(db, hh, checking, date(2025, 1, 2), 3000, description="PAYROLL")
    recent = _txn(db, hh, checking, date(2026, 10, 2), 3000, description="PAYROLL")

    recognize_household(db, household_id=hh.id, since=date(2026, 9, 1))
    assert old.category_id is None
    assert recent.category_id is not None


def test_income_categories_only_returns_income_kinds(db):
    hh = _household(db)
    _income_category(db, hh, "Salary")
    db.add(Category(household_id=hh.id, name="Groceries", kind="expense"))
    db.flush()

    assert set(income_categories(db, hh.id)) == {"salary"}


def test_transfer_flagged_rows_are_excluded_from_income_analytics(db):
    """The recognised transfer legs must stop inflating measured income."""
    from app.analytics.income_allocation import calculate_income_allocation

    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Sapphire", "credit_card")
    salary = _income_category(db, hh, "Salary")

    day = date(2026, 10, 15)
    _txn(
        db,
        hh,
        checking,
        day,
        5000,
        description="PAYROLL ACH CREDIT",
        category=salary,
        category_source="system",
    )
    _txn(db, hh, checking, day, -1200, payee="Chase Credit Card")
    _txn(db, hh, card, day + timedelta(days=2), 1200, description="Payment Thank You")

    recognize_household(db, household_id=hh.id)
    result = calculate_income_allocation(
        db, hh.id, start_date=day, end_date=day + timedelta(days=31)
    )
    month = next(m for m in result["metrics"]["months"] if m["period"] == "2026-10")
    assert Decimal(str(month["income"])) == Decimal("5000")


def _owner(db, hh) -> User:
    user = User(
        household_id=hh.id,
        email=f"owner-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="x",
        display_name="Owner",
    )
    db.add(user)
    db.flush()
    return user


def test_import_path_recognises_deposits_and_payments(db):
    """The wiring, not just the rules: an import must emerge classified.

    This is the regression for the reported bug — connector imports used to land
    every row with no category and `is_transfer=False`.
    """
    from app.imports.csv_import import RawTransaction
    from app.services.imports import commit_raw_transactions

    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Sapphire", "credit_card")
    salary = _income_category(db, hh, "Salary")
    owner = _owner(db, hh)

    def raw(day, amount, description, external_id):
        return RawTransaction(
            external_id=external_id,
            posted_date=day,
            amount=Decimal(str(amount)),
            description=description,
        )

    commit_raw_transactions(
        db,
        household_id=hh.id,
        user=owner,
        source_type="simplefin",
        file_name="Spend",
        account_id=str(checking.id),
        items=[
            (raw(date(2026, 10, 2), 5300.65, "PAYROLL GREATER LONG ISL ACH CREDIT", "s1"), None),
            (raw(date(2026, 10, 2), -5177.57, "CHASE CREDIT CARD", "s2"), None),
        ],
    )
    commit_raw_transactions(
        db,
        household_id=hh.id,
        user=owner,
        source_type="simplefin",
        file_name="Sapphire",
        account_id=str(card.id),
        items=[
            (raw(date(2026, 10, 4), 5177.57, "Payment Thank You-Mobile", "c1"), None),
            (raw(date(2026, 10, 9), 1020.84, "OATH ANIMAL HOSPITAL", "c2"), None),
        ],
    )

    rows = {row.source_transaction_id: row for row in db.query(Transaction).all()}
    assert rows["s1"].category_id == salary.id
    assert rows["s1"].category_source == "system"
    assert rows["s2"].is_transfer is True
    assert rows["c1"].is_transfer is True
    # A merchant credit is a refund, not a payment.
    assert rows["c2"].is_transfer is False
