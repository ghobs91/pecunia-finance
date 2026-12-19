"""Deterministic analytics: transfers, cash flow, savings rate, net worth,
spending, reserves, allocation, and the result envelope."""

from datetime import date, timedelta
from decimal import Decimal

from app import analytics
from app.analytics.base import is_complete_month, previous_period
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household
from app.models.investments import InvestmentHoldingSnapshot, InvestmentSecurity
from app.models.planning import AssetAllocationTarget, CashReservePolicy
from app.models.transactions import Category, Merchant, Transaction


def _household(db) -> Household:
    hh = Household(name="T", currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh, name, type_, balance=None) -> FinancialAccount:
    a = FinancialAccount(household_id=hh.id, name=name, type=type_, current_balance=balance)
    db.add(a)
    db.flush()
    return a


def _txn(
    db, hh, acct, day, amount, *, transfer=False, category=None, merchant=None, status="posted"
):
    t = Transaction(
        household_id=hh.id,
        account_id=acct.id,
        posted_date=day,
        amount=Decimal(str(amount)),
        is_transfer=transfer,
        status=status,
        category_id=category.id if category else None,
        merchant_id=merchant.id if merchant else None,
        payee=merchant.name if merchant else None,
    )
    db.add(t)
    return t


def test_transfers_excluded_from_cash_flow(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    savings = _account(db, hh, "Savings", "savings")

    d = date(2026, 1, 10)
    _txn(db, hh, checking, d, 5000)  # income
    _txn(db, hh, checking, d, -1000)  # expense
    _txn(db, hh, checking, d, -500, transfer=True)  # transfer out
    _txn(db, hh, savings, d, 500, transfer=True)  # transfer in
    db.commit()

    result = analytics.calculate_cash_flow(db, hh.id, start_date=d, end_date=d)
    m = result["metrics"]
    assert m["income"] == 5000.0
    assert m["expenses"] == -1000.0
    assert m["net_cash_flow"] == 4000.0
    assert m["transaction_count"] == 2

    rate = analytics.calculate_savings_rate(db, hh.id, start_date=d, end_date=d)
    assert rate["metrics"]["savings_rate"] == 0.8
    # Envelope completeness
    for key in (
        "inputs",
        "date_range",
        "included_accounts",
        "excluded_accounts",
        "metrics",
        "caveats",
        "methodology",
    ):
        assert key in result


def test_net_worth_sign_convention(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    cc = _account(db, hh, "Credit Card", "credit_card")
    as_of = date(2026, 2, 28)
    db.add(
        AccountBalanceSnapshot(
            account_id=checking.id, as_of_date=as_of, balance=5000, source="test"
        )
    )
    db.add(AccountBalanceSnapshot(account_id=cc.id, as_of_date=as_of, balance=-1000, source="test"))
    db.commit()

    result = analytics.calculate_net_worth(db, hh.id, as_of_date=as_of)
    m = result["metrics"]
    assert m["net_worth"] == 4000.0
    assert m["assets"] == 5000.0
    assert m["liabilities"] == -1000.0
    assert m["unknown_balance_account_count"] == 0


def test_net_worth_history_coverage(db):
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    savings = _account(db, hh, "Savings", "savings")
    # Savings only has snapshots from March onwards.
    for month in (1, 2, 3, 4):
        d = date(2026, month, 28)
        db.add(
            AccountBalanceSnapshot(
                account_id=checking.id, as_of_date=d, balance=1000 + month, source="test"
            )
        )
        if month >= 3:
            db.add(
                AccountBalanceSnapshot(
                    account_id=savings.id, as_of_date=d, balance=5000 + month, source="test"
                )
            )
    db.commit()

    result = analytics.calculate_net_worth_history(
        db, hh.id, start_date=date(2026, 1, 1), end_date=date(2026, 4, 30), interval="monthly"
    )
    series = result["metrics"]["series"]
    assert len(series) >= 4
    # Jan + Feb: only checking covered (coverage 0.5); Mar/Apr both (1.0).
    assert series[0]["coverage_fraction"] == 0.5
    assert series[-1]["coverage_fraction"] == 1.0
    assert series[-1]["net_worth"] > series[0]["net_worth"]
    assert any("uncovered" in c or "omitted" in c or "unknown" in c for c in result["caveats"])


def test_spending_by_category_and_merchant(db):
    hh = _household(db)
    acct = _account(db, hh, "Checking", "checking")
    groceries = Category(household_id=hh.id, name="Groceries", is_essential=True)
    dining = Category(household_id=hh.id, name="Dining Out", is_essential=False)
    db.add_all([groceries, dining])
    db.flush()
    safeway = Merchant(household_id=hh.id, name="Safeway", normalized_name="safeway")
    bistro = Merchant(household_id=hh.id, name="Bistro", normalized_name="bistro")
    db.add_all([safeway, bistro])
    db.flush()

    d = date(2026, 3, 5)
    _txn(db, hh, acct, d, -200, category=groceries, merchant=safeway)
    _txn(db, hh, acct, d, -50, category=dining, merchant=bistro)
    _txn(db, hh, acct, d, -80, category=groceries, merchant=safeway)
    db.commit()

    cats = analytics.spending_by_category(db, hh.id, start_date=d, end_date=d)
    by_name = {r["category_name"]: r for r in cats["metrics"]["categories"]}
    assert by_name["Groceries"]["total"] == 280.0
    assert by_name["Dining Out"]["total"] == 50.0
    assert cats["metrics"]["total_spending"] == 330.0
    assert cats["metrics"]["essential_spending"] == 280.0
    assert cats["metrics"]["non_essential_spending"] == 50.0
    assert cats["metrics"]["essential_share"] == round(280 / 330, 4)
    assert cats["metrics"]["non_essential_share"] == round(50 / 330, 4)
    assert by_name["Groceries"]["share_of_spending"] == round(280 / 330, 4)
    assert by_name["Groceries"]["category_group"] == "essential"
    assert by_name["Dining Out"]["category_group"] == "non_essential"


    merch = analytics.spending_by_merchant(db, hh.id, start_date=d, end_date=d)
    m_names = {r["merchant_name"]: r["total"] for r in merch["metrics"]["merchants"]}
    assert m_names["Safeway"] == 280.0
    assert m_names["Bistro"] == 50.0


def test_essential_monthly_spend_excludes_partial_month(db):
    hh = _household(db)
    acct = _account(db, hh, "Checking", "checking")
    rent = Category(household_id=hh.id, name="Housing", is_essential=True)
    fun = Category(household_id=hh.id, name="Fun", is_essential=False)
    db.add_all([rent, fun])
    db.flush()

    today = date.today()
    # Two full previous months: 1000/month essential.
    for offset in (2, 1):
        m = today.replace(day=1) - timedelta(days=offset * 28)
        _txn(db, hh, acct, m.replace(day=5), -1000, category=rent)
        _txn(db, hh, acct, m.replace(day=6), -500, category=fun)
    # Current (partial) month: big essential spend that must NOT count.
    _txn(db, hh, acct, today.replace(day=1), -9000, category=rent)
    db.commit()

    result = analytics.calculate_essential_monthly_spend(db, hh.id, lookback_months=2)
    assert result["metrics"]["average_essential_monthly_spend"] == 1000.0


def test_growth_comparison_periods(db):
    hh = _household(db)
    acct = _account(db, hh, "Checking", "checking")
    dining = Category(household_id=hh.id, name="Dining", is_essential=False)
    db.add(dining)
    db.flush()

    # Current month: 300. Equivalent days of previous month: 100.
    today = date.today()
    cur_start, cur_end = today.replace(day=1), today
    prev_start, prev_end = previous_period(cur_start, cur_end)
    _txn(db, hh, acct, cur_start, -300, category=dining)
    if prev_start <= prev_end:
        _txn(db, hh, acct, prev_start, -100, category=dining)
    db.commit()

    result = analytics.identify_spending_growth(
        db, hh.id, start_date=cur_start, end_date=cur_end, comparison_range="previous_period"
    )
    growth = result["metrics"]["growth_by_category"]
    dining_row = next(r for r in growth if r["category_name"] == "Dining")
    assert dining_row["current"] == 300.0
    assert dining_row["delta"] == 200.0


def test_is_complete_month():
    assert is_complete_month(date(2026, 1, 1), date(2026, 1, 31))
    assert not is_complete_month(date(2026, 1, 15), date(2026, 2, 15))
    assert not is_complete_month(date(2026, 1, 1), date(2026, 1, 20))


def test_emergency_fund_and_projection(db):
    from app.analytics.base import today_utc

    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking", balance=12000)
    db.add(
        CashReservePolicy(
            household_id=hh.id,
            target_months=6,
            included_account_types=[
                "checking",
                "savings",
                "money_market",
                "certificate_of_deposit",
            ],
        )
    )
    rent = Category(household_id=hh.id, name="Housing", is_essential=True)
    db.add(rent)
    db.flush()

    today = today_utc()
    db.add(
        AccountBalanceSnapshot(
            account_id=checking.id, as_of_date=today, balance=12000, source="test"
        )
    )
    for offset in (2, 1):
        m = today.replace(day=1) - timedelta(days=offset * 28)
        _txn(db, hh, checking, m.replace(day=5), -2000, category=rent)
    db.commit()

    fund = analytics.calculate_emergency_fund_position(db, hh.id, target_months=6)
    assert fund["metrics"]["essential_monthly_spend"] == 2000.0
    assert fund["metrics"]["emergency_fund_target"] == 12000.0
    assert fund["metrics"]["surplus_vs_target"] == 0.0
    assert fund["metrics"]["months_covered"] == 6.0

    proj = analytics.project_month_end_cash_balance(db, hh.id)
    assert proj["metrics"]["current_cash"] == 12000.0
    assert "projected_month_end_cash" in proj["metrics"]


def test_asset_allocation_and_drift(db):
    from app.analytics.base import today_utc

    hh = _household(db)
    acct = _account(db, hh, "Brokerage", "brokerage")
    vti = InvestmentSecurity(
        household_id=hh.id, ticker="VTI", name="Total Market", asset_class="us_equity"
    )
    bnd = InvestmentSecurity(household_id=hh.id, ticker="BND", name="Bonds", asset_class="bonds")
    db.add_all([vti, bnd])
    db.flush()

    as_of = today_utc()
    db.add(
        InvestmentHoldingSnapshot(
            account_id=acct.id,
            security_id=vti.id,
            as_of_date=as_of,
            quantity=10,
            price=200,
            market_value=2000,
            source="test",
        )
    )
    db.add(
        InvestmentHoldingSnapshot(
            account_id=acct.id,
            security_id=bnd.id,
            as_of_date=as_of,
            quantity=10,
            price=100,
            market_value=1000,
            source="test",
        )
    )
    db.add(
        AssetAllocationTarget(
            household_id=hh.id, name="US Equity", asset_class="us_equity", target_percent=0.5
        )
    )
    db.add(
        AssetAllocationTarget(
            household_id=hh.id, name="Bonds", asset_class="bonds", target_percent=0.5
        )
    )
    db.commit()

    alloc = analytics.calculate_asset_allocation(db, hh.id, as_of_date=as_of)
    assert alloc["metrics"]["total_investable_value"] == 3000.0
    by_class = {r["asset_class"]: r["share"] for r in alloc["metrics"]["allocation"]}
    assert by_class["us_equity"] == round(2 / 3, 4)
    assert by_class["bonds"] == round(1 / 3, 4)

    drift = analytics.calculate_allocation_drift(db, hh.id, as_of_date=as_of)
    us_row = next(r for r in drift["metrics"]["drift"] if r["asset_class"] == "us_equity")
    assert round(us_row["drift_percentage_points"], 4) == round(2 / 3 - 0.5, 4)


def test_data_quality_report(db):
    from app.analytics.base import today_utc

    hh = _household(db)
    acct = _account(db, hh, "Checking", "checking")
    _txn(db, hh, acct, today_utc(), -10)
    db.commit()
    result = analytics.generate_data_quality_report(db, hh.id)
    assert result["metrics"]["overall_quality"] in {"good", "partial", "stale", "missing"}
    assert "months_in_window" in result["metrics"]


def test_unusual_transactions_screen(db):
    from app.analytics.base import today_utc

    hh = _household(db)
    acct = _account(db, hh, "Checking", "checking")
    groceries = Category(household_id=hh.id, name="Groceries")
    db.add(groceries)
    db.flush()
    m = Merchant(household_id=hh.id, name="Safeway", normalized_name="safeway")
    db.add(m)
    db.flush()

    base = today_utc() - timedelta(days=30)
    for i in range(12):
        _txn(db, hh, acct, base + timedelta(days=i), -100, category=groceries, merchant=m)
    _txn(db, hh, acct, base + timedelta(days=20), -2500, category=groceries, merchant=m)
    db.commit()

    result = analytics.detect_unusual_transactions(
        db, hh.id, start_date=base, end_date=base + timedelta(days=30)
    )
    flagged = result["metrics"]["unusual_transactions"]
    assert any(t["amount"] == 2500.0 for t in flagged)
    assert not any(t["amount"] == 100.0 for t in flagged)


def test_recurring_detection_finds_subscription(db):
    hh = _household(db)
    acct = _account(db, hh, "Credit Card", "credit_card")
    subs = Category(household_id=hh.id, name="Subscriptions")
    db.add(subs)
    db.flush()
    m = Merchant(household_id=hh.id, name="Netflix", normalized_name="netflix")
    db.add(m)
    db.flush()

    today = date.today()
    for offset in range(5, 0, -1):
        d = today - timedelta(days=offset * 30)
        _txn(db, hh, acct, d, -15.49, category=subs, merchant=m)
    db.commit()

    result = analytics.detect_recurring_expenses(db, hh.id)
    candidates = result["metrics"]["candidates"]
    assert any(c["name"] == "Netflix" for c in candidates)


def test_monthly_by_category_series(seeded_db):
    from datetime import date

    from dateutil.relativedelta import relativedelta
    from sqlalchemy import select

    db = seeded_db
    end = date.today()
    start = (end - relativedelta(months=5)).replace(day=1)
    result = analytics.spending_monthly_by_category(
        db, db.scalar(select(Household)).id, start_date=start, end_date=end
    )
    m = result["metrics"]
    assert len(m["categories"]) > 0
    assert len(m["series"]) >= 5
    # Each month point carries the category keys and an unsigned total.
    sample = m["series"][0]
    assert any(k.startswith("cat:") for k in sample)
    assert sample["total"] > 0


def test_category_merchant_flows(db):
    hh = _household(db)
    acct = _account(db, hh, "Checking", "checking")
    groceries = Category(household_id=hh.id, name="Groceries")
    dining = Category(household_id=hh.id, name="Dining")
    db.add_all([groceries, dining])
    db.flush()
    safeway = Merchant(household_id=hh.id, name="Safeway", normalized_name="safeway")
    bistro = Merchant(household_id=hh.id, name="Bistro", normalized_name="bistro")
    db.add_all([safeway, bistro])
    db.flush()

    d = date(2026, 4, 3)
    _txn(db, hh, acct, d, -120, category=groceries, merchant=safeway)
    _txn(db, hh, acct, d, -80, category=groceries, merchant=safeway)
    _txn(db, hh, acct, d, -45, category=dining, merchant=bistro)
    db.commit()

    result = analytics.spending_category_merchant_flows(db, hh.id, start_date=d, end_date=d)
    flows = result["metrics"]["flows"]
    assert result["metrics"]["total_spending"] == 245.0
    by_pair = {(f["category_name"], f["merchant_name"]): f["total"] for f in flows}
    assert by_pair[("Groceries", "Safeway")] == 200.0
    assert by_pair[("Dining", "Bistro")] == 45.0
    # Envelope intact.
    assert result["methodology"] and result["date_range"]["start"] == d.isoformat()


def test_category_merchant_flows_skip_transfer_kind_categories(db):
    hh = _household(db)
    acct = _account(db, hh, "Brokerage", "brokerage")
    investments = Category(household_id=hh.id, name="Investments", kind="transfer")
    groceries = Category(household_id=hh.id, name="Groceries")
    db.add_all([investments, groceries])
    db.flush()
    vanguard = Merchant(household_id=hh.id, name="Vanguard", normalized_name="vanguard")
    safeway = Merchant(household_id=hh.id, name="Safeway", normalized_name="safeway")
    db.add_all([vanguard, safeway])
    db.flush()

    d = date(2026, 5, 4)
    _txn(db, hh, acct, d, -1500, category=investments, merchant=vanguard)
    _txn(db, hh, acct, d, -90, category=groceries, merchant=safeway)
    db.commit()

    result = analytics.spending_category_merchant_flows(db, hh.id, start_date=d, end_date=d)
    flows = result["metrics"]["flows"]
    assert result["metrics"]["total_spending"] == 90.0
    assert [(f["category_name"], f["merchant_name"]) for f in flows] == [("Groceries", "Safeway")]


def test_cash_allocation_summary(db):
    from app.analytics.base import today_utc

    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    savings = _account(db, hh, "Savings", "savings")
    db.add(
        AccountBalanceSnapshot(
            account_id=checking.id, as_of_date=today_utc(), balance=1000, source="test"
        )
    )
    db.add(
        AccountBalanceSnapshot(
            account_id=savings.id, as_of_date=today_utc(), balance=3000, source="test"
        )
    )
    db.commit()

    result = analytics.calculate_cash_allocation_summary(db, hh.id)
    assert result["metrics"]["total_cash"] == 4000.0
    by_type = {r["type"]: r["total"] for r in result["metrics"]["by_type"]}
    assert by_type["checking"] == 1000.0
    assert by_type["savings"] == 3000.0


def test_cash_flow_reports_period_coverage(db):
    """A year-to-date range over four months of data must say so.

    Regression: the overview reported a "year" income figure computed from
    whatever history existed, with no signal that most months were empty.
    """
    hh = _household(db)
    checking = _account(db, hh, "Checking", "checking")
    _txn(db, hh, checking, date(2026, 9, 15), 5000)
    _txn(db, hh, checking, date(2026, 10, 15), 5000)
    _txn(db, hh, checking, date(2026, 10, 16), -800)
    db.commit()

    result = analytics.calculate_cash_flow(
        db, hh.id, start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
    )
    m = result["metrics"]
    assert m["income"] == 10000.0
    assert m["months_in_range"] == 12
    assert m["months_with_data"] == 2
    assert m["coverage_start"] == "2026-09-15"
    assert m["coverage_end"] == "2026-10-16"
    assert m["missing_months"][:2] == ["2026-01", "2026-02"]
    assert "2026-09" not in m["missing_months"]
    assert m["months_with_income"] == 2
    assert m["income_starts"] == "2026-09-15"
    assert any("2 of 12 months" in caveat for caveat in result["caveats"])

    # Savings rate carries the same coverage, since it is read side by side.
    rate = analytics.calculate_savings_rate(
        db, hh.id, start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
    )
    assert rate["metrics"]["months_with_data"] == 2

    # A range fully inside the covered stretch reports full coverage.
    full = analytics.calculate_cash_flow(
        db, hh.id, start_date=date(2026, 9, 1), end_date=date(2026, 10, 31)
    )
    assert full["metrics"]["months_with_data"] == 2
    assert full["metrics"]["missing_months"] == []
    assert not any("undercounted" in caveat for caveat in full["caveats"])


def test_income_allocation_year_bucket_states_its_window(db):
    """A 'year' row built from a short range must not read as a calendar-year total."""
    from app.analytics.income_allocation import calculate_income_allocation

    household = _household(db)
    checking = _account(db, household, "Checking", "checking")
    _txn(db, household, checking, date(2026, 10, 1), 5000)
    db.commit()

    short = calculate_income_allocation(
        db, household.id, start_date=date(2026, 9, 1), end_date=date(2026, 11, 27)
    )
    year_row = short["metrics"]["years"][0]
    assert year_row["label"] == "2026"
    assert year_row["window_label"] == "Sep 1 – Nov 27, 2026"
    assert year_row["is_partial"] is True
    assert any("not a full-year total" in c for c in year_row["caveats"])

    full = calculate_income_allocation(
        db, household.id, start_date=date(2026, 1, 1), end_date=date(2026, 12, 31)
    )
    full_year = full["metrics"]["years"][0]
    assert full_year["window_label"] == "Jan 1 – Dec 31, 2026"
    assert not any("not a full-year total" in c for c in full_year["caveats"])
    assert full_year["income"] == short["metrics"]["years"][0]["income"]


def test_allocation_counts_cash_side_brokerage_transfers_as_investments(db):
    """A statement import can carry the brokerage outflow without the brokerage
    leg; that money must show as wealth building, not vanish."""
    from app.analytics.income_allocation import calculate_income_allocation
    from app.models.transactions import Category

    household = _household(db)
    checking = _account(db, household, "Checking", "checking")
    _account(db, household, "Brokerage", "brokerage")  # no brokerage-side rows
    investments = Category(household_id=household.id, name="Investments", kind="transfer")
    db.add(investments)
    db.flush()

    d = date(2026, 3, 2)
    _txn(db, household, checking, d, 10000)
    _txn(db, household, checking, d, -2500, transfer=True, category=investments)
    db.commit()

    result = calculate_income_allocation(
        db, household.id, start_date=date(2026, 3, 1), end_date=date(2026, 3, 31)
    )
    period = result["metrics"]["months"][0]
    assert period["investing_total"] == 2500
    assert period["investment_contributions"] == 2500
    assert period["spending_total"] == 0
    assert period["saving_total"] == 7500
