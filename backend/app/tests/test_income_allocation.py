"""Income allocation: investing, spending, and saving, by month and year."""

from datetime import date
from decimal import Decimal

from app import analytics
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household, User
from app.models.investments import InvestmentTransaction
from app.models.transactions import Category, Transaction
from app.tests.helpers import register_bootstrap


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


def _category(db, hh, name, kind="expense", essential=False) -> Category:
    category = Category(
        household_id=hh.id, name=name, kind=kind, is_essential=essential
    )
    db.add(category)
    db.flush()
    return category


def _txn(db, hh, account, day, amount, *, transfer=False, category=None, payee=None, merchant_id=None):
    txn = Transaction(
        household_id=hh.id,
        account_id=account.id,
        posted_date=day,
        amount=Decimal(str(amount)),
        is_transfer=transfer,
        status="posted",
        category_id=category.id if category else None,
        payee=payee,
        merchant_id=merchant_id,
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


def test_income_allocation_separates_investing_from_spending(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    brokerage = _account(db, hh, "Brokerage", "brokerage")

    salary = _category(db, hh, "Salary", "income")
    groceries = _category(db, hh, "Groceries", essential=True)
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -500, category=groceries)
    _txn(db, hh, checking, day, -1000, transfer=True, category=transfer)
    _txn(db, hh, brokerage, day, 1000, transfer=True, category=transfer)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["income"] == 5000.0
    assert month["investment_contributions"] == 1000.0
    assert month["mortgage_payments"] == 0.0
    assert month["investing_total"] == 1000.0
    assert month["spending_total"] == 500.0
    assert month["spending_essential"] == 500.0
    assert month["spending_non_essential"] == 0.0
    assert month["saving_total"] == 3500.0
    assert month["cash_reserves_used"] == 0.0
    assert month["unallocated"] == 3500.0
    assert month["is_partial"] is False

    categories = {row["name"]: row for row in month["spending_categories"]}
    assert categories["Groceries"]["total"] == 500.0
    assert categories["Groceries"]["is_essential"] is True


def test_income_allocation_splits_spending_into_essential_and_non_essential(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")

    salary = _category(db, hh, "Salary", "income")
    groceries = _category(db, hh, "Groceries", essential=True)
    rent = _category(db, hh, "Rent", essential=True)
    dining = _category(db, hh, "Dining", essential=False)

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -500, category=groceries)
    _txn(db, hh, checking, day, -1200, category=rent)
    _txn(db, hh, checking, day, -300, category=dining)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["spending_total"] == 2000.0
    assert month["spending_essential"] == 1700.0
    assert month["spending_non_essential"] == 300.0
    rows = {row["name"]: row for row in month["spending_categories"]}
    assert rows["Groceries"]["is_essential"] is True
    assert rows["Rent"]["is_essential"] is True
    assert rows["Dining"]["is_essential"] is False


def test_investment_category_outflows_count_as_investing_not_spending(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    brokerage = _account(db, hh, "Brokerage", "brokerage")

    salary = _category(db, hh, "Salary", "income")
    investments = _category(db, hh, "Investments", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, brokerage, day, -1200, category=investments)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["spending_total"] == 0.0
    assert month["spending_categories"] == []
    assert month["investment_contributions"] == 1200.0
    assert month["investing_total"] == 1200.0
    assert month["saving_total"] == 3800.0


def test_contribution_recorded_on_both_sides_counts_once(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    brokerage = _account(db, hh, "Brokerage", "brokerage")

    salary = _category(db, hh, "Salary", "income")
    investments = _category(db, hh, "Investments", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -2000, transfer=True, category=investments)
    _txn(db, hh, brokerage, day, 2000, category=investments)
    _txn(db, hh, brokerage, date(2025, 1, 16), -1800, category=investments)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["investment_contributions"] == 2000.0
    assert month["investing_total"] == 2000.0
    assert month["saving_total"] == 3000.0


def test_payroll_contribution_inside_retirement_account_is_investing(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    retirement = _account(db, hh, "401k", "retirement")

    salary = _category(db, hh, "Salary", "income")
    investments = _category(db, hh, "Investments", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, retirement, day, 600, category=investments)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["investment_contributions"] == 600.0
    assert month["spending_total"] == 0.0


def test_retirement_payroll_counts_even_when_a_ledger_transfer_exists(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    retirement = _account(db, hh, "401k", "retirement")
    salary = _category(db, hh, "Salary", "income")
    investments = _category(db, hh, "Investments", "transfer")
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1000, transfer=True, category=transfer)
    _txn(db, hh, retirement, day, 1000, transfer=True, category=transfer)
    _txn(db, hh, retirement, day, 600, category=investments)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["investment_contributions"] == 1600.0


def test_retirement_dividends_are_not_contributions(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    retirement = _account(db, hh, "401k", "retirement")
    salary = _category(db, hh, "Salary", "income")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, retirement, day, 50)
    db.commit()

    # Description-bearing dividend row must be ignored.
    dividend = Transaction(
        household_id=hh.id,
        account_id=retirement.id,
        posted_date=day,
        amount=Decimal("75"),
        status="posted",
        payee="Vanguard",
        original_description="DIVIDEND RECEIVED",
    )
    db.add(dividend)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    # Only the uncategorized 50 (a payroll purchase) counts; 75 and 50 both
    # uncategorized actually count, so isolate via the description row below.
    assert month["investment_contributions"] == 50.0


def test_mortgage_payment_counts_in_full_as_investing_not_spending(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    mortgage = _account(db, hh, "Mortgage", "mortgage", balance=-199500)

    salary = _category(db, hh, "Salary", "income")
    mortgage_cat = _category(db, hh, "Mortgage", "transfer")

    _snapshot(db, mortgage, date(2024, 12, 31), -200000)
    _snapshot(db, mortgage, date(2025, 1, 31), -199500)

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1500, category=mortgage_cat)
    _txn(db, hh, mortgage, day, 1500, transfer=True, category=mortgage_cat)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["mortgage_payments"] == 1500.0
    assert month["investing_total"] == 1500.0
    # Interest/escrow is not separated out: the whole payment is investing.
    assert month["spending_total"] == 0.0
    assert month["spending_categories"] == []
    assert month["saving_total"] == 3500.0


def test_mortgage_payment_with_only_cash_side_mortgage_category(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    salary = _category(db, hh, "Salary", "income")
    mortgage_cat = _category(db, hh, "Mortgage", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1500, category=mortgage_cat)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["mortgage_payments"] == 1500.0
    assert month["spending_total"] == 0.0
    assert any("No mortgage account" in caveat for caveat in month["caveats"]) is False


def test_mortgage_transfer_only_on_mortgage_side_counts_once(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    mortgage = _account(db, hh, "Mortgage", "mortgage")

    salary = _category(db, hh, "Salary", "income")
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1500, transfer=True, category=transfer)
    _txn(db, hh, mortgage, day, 1500, transfer=True, category=transfer)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["mortgage_payments"] == 1500.0
    assert month["spending_total"] == 0.0


def test_escrow_interest_servicing_row_is_not_new_investing(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    mortgage = _account(db, hh, "Mortgage", "mortgage")
    salary = _category(db, hh, "Salary", "income")
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1500, transfer=True, category=transfer)
    _txn(db, hh, mortgage, day, 1500, transfer=True, category=transfer)
    escrow = Transaction(
        household_id=hh.id,
        account_id=mortgage.id,
        posted_date=day,
        amount=Decimal("120"),
        is_transfer=True,
        status="posted",
        original_description="INTEREST ON ESCROW",
    )
    db.add(escrow)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")

    assert month["mortgage_payments"] == 1500.0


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
    assert month["investment_contributions"] == 700.0
    assert month["investing_total"] == 700.0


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
    assert month["investment_contributions"] == 1000.0


def test_education_savings_account_and_529_cash_contribution(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    education = _account(db, hh, "529 Plan", "education_savings")
    salary = _category(db, hh, "Salary", "income")

    day = date(2025, 1, 10)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, education, day, 300, transfer=True)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")
    assert month["investment_contributions"] == 300.0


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
    assert year["saving_total"] == 9200.0
    assert year["unallocated"] == 9200.0
    assert year["is_partial"] is True


def test_outflows_above_income_report_cash_reserves_used(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    salary = _category(db, hh, "Salary", "income")
    groceries = _category(db, hh, "Groceries")

    _txn(db, hh, checking, date(2025, 1, 10), 100, category=salary)
    _txn(db, hh, checking, date(2025, 1, 11), -200, category=groceries)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 1, 31)
    )
    month = _month(result, "2025-01")
    assert month["saving_total"] == 0.0
    assert month["cash_reserves_used"] == 100.0
    assert month["unallocated"] == -100.0
    assert any("existing cash" in caveat for caveat in month["caveats"])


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

    _txn(db, hh, checking, date(2025, 1, 10), 100, category=salary)
    _txn(db, hh, checking, date(2025, 1, 11), -200, category=groceries)
    _txn(db, hh, checking, date(2025, 2, 10), 300, category=salary)
    _txn(db, hh, checking, date(2025, 2, 11), -100, category=groceries)
    db.commit()

    result = analytics.calculate_income_allocation(
        db, hh.id, start_date=date(2025, 1, 1), end_date=date(2025, 2, 28)
    )
    months = {month["period"]: month for month in result["metrics"]["months"]}
    assert any("existing cash" in caveat for caveat in months["2025-01"]["caveats"])
    assert not any("existing cash" in caveat for caveat in result["caveats"])


def test_segment_transaction_ids_match_income_spending_groups_and_category(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    salary = _category(db, hh, "Salary", "income")
    groceries = _category(db, hh, "Groceries", essential=True)
    dining = _category(db, hh, "Dining", essential=False)

    day = date(2025, 1, 15)
    income = _txn(db, hh, checking, day, 5000, category=salary)
    grocery = _txn(db, hh, checking, day, -120, category=groceries)
    dinner = _txn(db, hh, checking, day, -40, category=dining)
    db.commit()

    def ids(**kwargs):
        return set(
            analytics.income_allocation_segment_transaction_ids(
                db,
                hh.id,
                start_date=date(2025, 1, 1),
                end_date=date(2025, 1, 31),
                **kwargs,
            )["transaction_ids"]
        )

    assert ids(segment="income") == {income.id}
    assert ids(segment="spending") == {grocery.id, dinner.id}
    assert ids(segment="essential") == {grocery.id}
    assert ids(segment="non_essential") == {dinner.id}
    assert ids(segment="category", category="Groceries") == {grocery.id}


def test_segment_transaction_ids_match_investing_and_mortgage(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    brokerage = _account(db, hh, "Brokerage", "brokerage")
    mortgage = _account(db, hh, "Mortgage", "mortgage")
    salary = _category(db, hh, "Salary", "income")
    mortgage_cat = _category(db, hh, "Mortgage", "transfer")
    transfer = _category(db, hh, "Internal Transfer", "transfer")

    day = date(2025, 1, 15)
    _txn(db, hh, checking, day, 5000, category=salary)
    _txn(db, hh, checking, day, -1000, transfer=True, category=transfer)
    contribution_invest = _txn(db, hh, brokerage, day, 1000, transfer=True, category=transfer)
    mortgage_cash = _txn(db, hh, checking, day, -1500, category=mortgage_cat)
    _txn(db, hh, mortgage, day, 1500, transfer=True, category=mortgage_cat)
    db.commit()

    def ids(**kwargs):
        return set(
            analytics.income_allocation_segment_transaction_ids(
                db,
                hh.id,
                start_date=date(2025, 1, 1),
                end_date=date(2025, 1, 31),
                **kwargs,
            )["transaction_ids"]
        )

    assert ids(segment="mortgage_payments") == {mortgage_cash.id}
    contributions = ids(segment="investment_contributions")
    assert contributions == {contribution_invest.id}
    assert ids(segment="investing") == contributions | {mortgage_cash.id}


def test_segment_transaction_ids_match_merchant_and_folded_merchants(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    groceries = _category(db, hh, "Groceries", essential=True)
    for index in range(13):
        _txn(
            db,
            hh,
            checking,
            date(2025, 1, 10 + index),
            -(100 - index),
            category=groceries,
            payee=f"Merchant {index}",
        )
    db.commit()

    selected = analytics.income_allocation_segment_transaction_ids(
        db,
        hh.id,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 31),
        segment="merchant",
        category="Groceries",
        merchant_name="Merchant 0 (uncategorized payee)",
    )
    assert len(selected["transaction_ids"]) == 1

    folded = analytics.income_allocation_segment_transaction_ids(
        db,
        hh.id,
        start_date=date(2025, 1, 1),
        end_date=date(2025, 1, 31),
        segment="other_merchants",
        category="Groceries",
    )
    assert len(folded["transaction_ids"]) == 1
    assert folded["caveat"] and "12 largest" in folded["caveat"]


def test_income_allocation_segment_endpoint_returns_transactions(client, db):
    register_bootstrap(client)
    user = db.query(User).filter(User.email == "owner@example.com").one()
    hh = db.get(Household, user.household_id)
    checking = _account(db, hh, "Checking", "checking")
    groceries = _category(db, hh, "Groceries", essential=True)
    grocery = _txn(db, hh, checking, date(2025, 1, 15), -120, category=groceries)
    db.commit()

    response = client.get(
        "/api/analytics/income-allocation/transactions",
        params={
            "start": "2025-01-01",
            "end": "2025-01-31",
            "segment": "category",
            "category": "Groceries",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    assert body["transactions"][0]["id"] == str(grocery.id)
    assert body["transactions"][0]["amount"] == -120.0

    invalid = client.get(
        "/api/analytics/income-allocation/transactions",
        params={"start": "2025-01-01", "end": "2025-01-31", "segment": "bogus"},
    )
    assert invalid.status_code == 422
