"""Income allocation: wealth building versus spending, by month and year."""

from datetime import date
from decimal import Decimal

from app import analytics
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household
from app.models.investments import InvestmentTransaction
from app.models.transactions import Category, Transaction


def _household(db) -> Household:
    hh = Household(name="Allocation Test", currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh, name, type_, balance=None) -> FinancialAccount:
    account = FinancialAccount(
        household_id=hh.id, name=name, type=type_, current_balance=balance
    )
    db.add(account)
    db.flush()
    return account


def _category(db, hh, name, kind="expense") -> Category:
    category = Category(household_id=hh.id, name=name, kind=kind)
    db.add(category)
    db.flush()
    return category


def _txn(db, hh, account, day, amount, *, transfer=False, category=None):
    txn = Transaction(
        household_id=hh.id,
        account_id=account.id,
        posted_date=day,
        amount=Decimal(str(amount)),
        is_transfer=transfer,
        status="posted",
        category_id=category.id if category else None,
    )
    db.add(txn)
    return txn


def _snapshot(db, account, day, balance):
    db.add(
        AccountBalanceSnapshot(
            account_id=account.id,
            as_of_date=day,
            balance=Decimal(str(balance)),
            source="test",
        )
    )


def _month(result, key):
    return next(item for item in result["metrics"]["months"] if item["period"] == key)


def test_income_allocation_separates_investments_from_spending(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    brokerage = _account(db, hh, "Brokerage", "brokerage")

    salary = _category(db, hh, "Salary", "income")
    housing = _category(db, hh, "Housing")
    groceries = _category(db, hh, "Groceries")
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -2000, category=housing)
    _txn(db, hh, checking, day, -500, category=groceries)
    _txn(db, hh, checking, day, -1000, transfer=True, category=transfer)
    _txn(db, hh, brokerage, day, 1000, transfer=True, category=transfer)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["income"] == 5000.0
    assert month["investments"] == 1000.0
    assert month["mortgage_principal"] == 0.0
    assert month["wealth_total"] == 1000.0
    assert month["spending_total"] == 2500.0
    assert month["unallocated"] == 1500.0
    assert month["is_partial"] is False

    categories = {row["name"]: row["total"] for row in month["spending_categories"]}
    assert categories == {"Housing": 2000.0, "Groceries": 500.0}


def test_mortgage_principal_is_moved_out_of_housing_spending(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    mortgage = _account(db, hh, "Mortgage", "mortgage", balance=-199500)

    salary = _category(db, hh, "Salary", "income")
    housing = _category(db, hh, "Housing")

    _snapshot(db, mortgage, date(2024, 12, 31), -200000)
    _snapshot(db, mortgage, date(2025, 1, 31), -199500)

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1500, category=housing)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["mortgage_principal"] == 500.0
    assert month["wealth_total"] == 500.0
    # The full 1,500 payment was in Housing; only the 1,000 interest remains spending.
    assert month["spending_total"] == 1000.0
    assert month["mortgage_principal_deducted"] == 500.0
    categories = {row["name"]: row["total"] for row in month["spending_categories"]}
    assert categories["Housing"] == 1000.0


def test_transfer_only_mortgage_payment_splits_principal_and_interest(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    mortgage = _account(db, hh, "Mortgage", "mortgage", balance=-199500)

    salary = _category(db, hh, "Salary", "income")
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    _snapshot(db, mortgage, date(2024, 12, 31), -200000)
    _snapshot(db, mortgage, date(2025, 1, 31), -199500)

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1500, transfer=True, category=transfer)
    _txn(db, hh, mortgage, day, 1500, transfer=True, category=transfer)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["mortgage_principal"] == 500.0
    assert month["wealth_total"] == 500.0
    assert month["spending_total"] == 1000.0
    assert month["unallocated"] == 3500.0
    categories = {row["name"]: row["total"] for row in month["spending_categories"]}
    assert categories["Mortgage interest & escrow"] == 1000.0
    assert any("split into principal" in caveat for caveat in month["caveats"])


def test_explicit_contribution_used_only_without_ledger_transfer(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    brokerage = _account(db, hh, "Brokerage", "brokerage")

    salary = _category(db, hh, "Salary", "income")
    day = date(2025, 1, 10)
    _txn(db, hh, checking, day, 5000, category=salary)
    db.add(
        InvestmentTransaction(
            household_id=hh.id,
            account_id=brokerage.id,
            trade_date=day,
            type="contribution",
            amount=Decimal("700.00"),
        )
    )
    # A buy is an internal cash-to-securities move, never a new contribution.
    db.add(
        InvestmentTransaction(
            household_id=hh.id,
            account_id=brokerage.id,
            trade_date=day,
            type="buy",
            amount=Decimal("-700.00"),
        )
    )
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")
    assert month["investments"] == 700.0
    assert month["wealth_total"] == 700.0


def test_explicit_contribution_ignored_when_ledger_transfer_exists(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    brokerage = _account(db, hh, "Brokerage", "brokerage")
    salary = _category(db, hh, "Salary", "income")
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    day = date(2025, 1, 10)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1000, transfer=True, category=transfer)
    _txn(db, hh, brokerage, day, 1000, transfer=True, category=transfer)
    db.add(
        InvestmentTransaction(
            household_id=hh.id,
            account_id=brokerage.id,
            trade_date=day,
            type="contribution",
            amount=Decimal("700.00"),
        )
    )
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")
    assert month["investments"] == 1000.0


def test_years_aggregate_all_months_in_the_range(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    salary = _category(db, hh, "Salary", "income")
    groceries = _category(db, hh, "Groceries")

    _txn(db, hh, checking, date(2025, 1, 10), 5000, category=salary)
    _txn(db, hh, checking, date(2025, 1, 11), -500, category=groceries)
    _txn(db, hh, checking, date(2025, 2, 10), 5000, category=salary)
    _txn(db, hh, checking, date(2025, 2, 11), -300, category=groceries)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 2, 28)
    )
    assert [month["period"] for month in result["metrics"]["months"]] == ["2025-01", "2025-02"]
    year = result["metrics"]["years"][0]
    assert year["period"] == "2025"
    assert year["income"] == 10000.0
    assert year["spending_total"] == 800.0
    assert year["unallocated"] == 9200.0
    assert year["is_partial"] is True  # the range stops in February


def test_year_is_partial_when_recorded_history_starts_mid_year(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    salary = _category(db, hh, "Salary", "income")

    _txn(db, hh, checking, date(2025, 6, 15), 5000, category=salary)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 12, 31)
    )
    year = result["metrics"]["years"][0]
    assert year["period"] == "2025"
    assert year["is_partial"] is True
    assert any("marked partial" in caveat for caveat in result["caveats"])


def test_year_fully_covered_by_history_is_not_partial(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    salary = _category(db, hh, "Salary", "income")
    groceries = _category(db, hh, "Groceries")

    _txn(db, hh, checking, date(2025, 1, 1), 5000, category=salary)
    _txn(db, hh, checking, date(2025, 12, 31), -400, category=groceries)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 12, 31)
    )
    year = result["metrics"]["years"][0]
    assert year["period"] == "2025"
    assert year["is_partial"] is False


def test_period_specific_caveat_does_not_leak_to_top_level(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    salary = _category(db, hh, "Salary", "income")
    groceries = _category(db, hh, "Groceries")

    # January outspends its income; February does not.
    _txn(db, hh, checking, date(2025, 1, 10), 100, category=salary)
    _txn(db, hh, checking, date(2025, 1, 11), -200, category=groceries)
    _txn(db, hh, checking, date(2025, 2, 10), 300, category=salary)
    _txn(db, hh, checking, date(2025, 2, 11), -100, category=groceries)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 2, 28)
    )
    months = {month["period"]: month for month in result["metrics"]["months"]}
    assert any("Outflows exceeded income" in caveat for caveat in months["2025-01"]["caveats"])
    assert not any("Outflows exceeded income" in caveat for caveat in result["caveats"])
