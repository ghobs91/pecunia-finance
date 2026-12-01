"""Investment performance: cost basis, contributions vs. growth, TWR and IRR."""

from datetime import date
from decimal import Decimal

import pytest

from app import analytics
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household
from app.models.investments import InvestmentHoldingSnapshot, InvestmentSecurity, InvestmentTransaction
from app.models.transactions import Category, Transaction
from app.tests.helpers import csrf_headers, register_bootstrap

START = date(2026, 1, 1)
MID = date(2026, 1, 15)
END = date(2026, 2, 1)


def _household(db, name="Investor") -> Household:
    hh = Household(name=name, currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh, *, name="Brokerage", type_="brokerage") -> FinancialAccount:
    a = FinancialAccount(household_id=hh.id, name=name, type=type_, current_balance=0)
    db.add(a)
    db.flush()
    return a


def _snapshot(db, acct, day, balance):
    db.add(
        AccountBalanceSnapshot(
            account_id=acct.id, as_of_date=day, balance=Decimal(str(balance)), source="test"
        )
    )
    db.flush()


def _security(db, hh, *, ticker="VTI", name="Vanguard Total Stock Market ETF", asset_class="us_equity"):
    s = InvestmentSecurity(household_id=hh.id, ticker=ticker, name=name, asset_class=asset_class)
    db.add(s)
    db.flush()
    return s


def _holding(db, acct, security, day, *, quantity, price=None, market_value=None):
    db.add(
        InvestmentHoldingSnapshot(
            account_id=acct.id,
            security_id=security.id,
            as_of_date=day,
            quantity=Decimal(str(quantity)),
            price=Decimal(str(price)) if price is not None else None,
            market_value=Decimal(str(market_value)) if market_value is not None else None,
            source="test",
        )
    )
    db.flush()


def _itxn(db, hh, acct, *, day, type_, security=None, quantity=None, price=None, amount=None, fees=0):
    db.add(
        InvestmentTransaction(
            household_id=hh.id,
            account_id=acct.id,
            security_id=security.id if security else None,
            trade_date=day,
            type=type_,
            quantity=Decimal(str(quantity)) if quantity is not None else None,
            price=Decimal(str(price)) if price is not None else None,
            amount=Decimal(str(amount)) if amount is not None else None,
            fees=Decimal(str(fees)),
            dedupe_hash=None,
        )
    )
    db.flush()


def _transfer_category(db, hh) -> Category:
    c = Category(household_id=hh.id, name="Internal Transfer", kind="transfer")
    db.add(c)
    db.flush()
    return c


def _ledger_transfer(db, hh, acct, category, day, amount):
    db.add(
        Transaction(
            household_id=hh.id,
            account_id=acct.id,
            category_id=category.id,
            posted_date=day,
            amount=Decimal(str(amount)),
            status="posted",
        )
    )
    db.flush()


def _perf(db, hh, **kwargs):
    return analytics.calculate_investment_performance(
        db, hh.id, start=kwargs.pop("start", START), end=kwargs.pop("end", END)
    )


# ---------------------------------------------------------------------------
# Value change without flows
# ---------------------------------------------------------------------------

def test_growth_without_flows_is_counted_as_performance(db):
    hh = _household(db)
    acct = _account(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 1100.00)
    db.commit()

    metrics = _perf(db, hh)["metrics"]
    account = metrics["accounts"][0]
    assert account["start_value"] == 1000.00
    assert account["end_value"] == 1100.00
    assert account["net_contributions"] == 0.0
    assert account["gain"] == 100.00
    assert account["simple_return"] == 0.10
    assert account["time_weighted_return"] == 0.10
    assert metrics["totals"]["gain"] == 100.00
    assert metrics["totals"]["time_weighted_return"] == 0.10


def test_contribution_is_not_counted_as_growth(db):
    hh = _household(db)
    acct = _account(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 1500.00)
    _itxn(db, hh, acct, day=MID, type_="contribution", amount=400.00)
    db.commit()

    metrics = _perf(db, hh)["metrics"]
    account = metrics["accounts"][0]
    assert account["net_contributions"] == 400.00
    assert account["gain"] == 100.00
    # (1500 − 400) / 1000 − 1: the deposit is removed from the ending value.
    assert account["time_weighted_return"] == 0.10
    assert metrics["flow_count"] == 1
    assert metrics["flows"][0]["source"] == "investment_transaction"


def test_withdrawal_is_added_back_to_ending_value(db):
    hh = _household(db)
    acct = _account(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 800.00)
    _itxn(db, hh, acct, day=MID, type_="withdrawal", amount=-300.00)
    db.commit()

    account = _perf(db, hh)["metrics"]["accounts"][0]
    assert account["net_contributions"] == -300.00
    assert account["gain"] == 100.00
    assert account["time_weighted_return"] == 0.10


def test_ledger_transfer_counts_when_there_are_no_explicit_flows(db):
    hh = _household(db)
    acct = _account(db, hh)
    transfer = _transfer_category(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 1200.00)
    _ledger_transfer(db, hh, acct, transfer, MID, 200.00)
    db.commit()

    result = _perf(db, hh)
    account = result["metrics"]["accounts"][0]
    assert account["net_contributions"] == 200.00
    assert account["gain"] == 0.00
    assert result["metrics"]["flows"][0]["source"] == "ledger_transfer"
    assert any("categorized as transfers" in c for c in result["caveats"])


def test_explicit_flows_win_over_ledger_transfers(db):
    hh = _household(db)
    acct = _account(db, hh)
    transfer = _transfer_category(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 1200.00)
    _itxn(db, hh, acct, day=MID, type_="contribution", amount=200.00)
    _ledger_transfer(db, hh, acct, transfer, MID, 200.00)
    db.commit()

    metrics = _perf(db, hh)["metrics"]
    assert metrics["flow_count"] == 1  # not double counted
    assert metrics["accounts"][0]["net_contributions"] == 200.00


# ---------------------------------------------------------------------------
# Cost basis
# ---------------------------------------------------------------------------

def test_cost_basis_and_unrealized_gain_from_buys(db):
    hh = _household(db)
    acct = _account(db, hh)
    vti = _security(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 1200.00)
    _itxn(db, hh, acct, day=date(2026, 1, 10), type_="buy", security=vti,
          quantity=10, price=100, amount=-1000.00)
    _holding(db, acct, vti, END, quantity=10, price=120, market_value=1200.00)
    db.commit()

    metrics = _perf(db, hh)["metrics"]
    position = metrics["positions"][0]
    assert position["cost_basis"] == 1000.00
    assert position["market_value"] == 1200.00
    assert position["unrealized_gain"] == 200.00
    assert position["unrealized_return"] == 0.20
    assert metrics["position_totals"]["cost_basis"] == 1000.00
    assert metrics["position_totals"]["unrealized_gain"] == 200.00


def test_sell_realizes_gain_at_average_cost(db):
    hh = _household(db)
    acct = _account(db, hh)
    vti = _security(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 900.00)
    _itxn(db, hh, acct, day=date(2026, 1, 5), type_="buy", security=vti,
          quantity=10, price=100, amount=-1000.00)
    _itxn(db, hh, acct, day=date(2026, 1, 20), type_="sell", security=vti,
          quantity=4, price=150, amount=600.00)
    _holding(db, acct, vti, END, quantity=6, price=150, market_value=900.00)
    db.commit()

    position = _perf(db, hh)["metrics"]["positions"][0]
    # Average cost stays 100/share: 400 released, 200 realized.
    assert position["realized_gain"] == 200.00
    assert position["cost_basis"] == 600.00
    assert position["unrealized_gain"] == 300.00


def test_dividends_are_reported_as_income_not_gain(db):
    hh = _household(db)
    acct = _account(db, hh)
    vti = _security(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 1080.00)
    _itxn(db, hh, acct, day=MID, type_="dividend", security=vti, amount=80.00)
    db.commit()

    metrics = _perf(db, hh)["metrics"]
    assert metrics["positions"][0]["income"] == 80.00
    assert metrics["position_totals"]["income"] == 80.00
    assert metrics["position_totals"]["unrealized_gain"] == 0.00


def test_fees_are_reported_per_position(db):
    hh = _household(db)
    acct = _account(db, hh)
    vti = _security(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, END, 1000.00)
    _itxn(db, hh, acct, day=MID, type_="buy", security=vti,
          quantity=1, price=100, amount=-100.00, fees=4.95)
    db.commit()

    assert _perf(db, hh)["metrics"]["position_totals"]["fees"] == 4.95


# ---------------------------------------------------------------------------
# Returns
# ---------------------------------------------------------------------------

def test_time_weighted_return_chains_snapshot_sub_periods(db):
    hh = _household(db)
    acct = _account(db, hh)
    _snapshot(db, acct, START, 1000.00)
    _snapshot(db, acct, date(2026, 1, 15), 1050.00)
    _snapshot(db, acct, END, 1155.00)
    db.commit()

    account = _perf(db, hh)["metrics"]["accounts"][0]
    assert account["sub_periods"] == 2
    # 1.05 × 1.10 − 1 = 0.155, not (1155 − 1000) / 1000 chained naively.
    assert account["time_weighted_return"] == 0.155


def test_money_weighted_return_approximates_annualized_growth(db):
    hh = _household(db)
    acct = _account(db, hh)
    year_start = date(2026, 1, 1)
    year_end = date(2026, 12, 31)
    _snapshot(db, acct, year_start, 10000.00)
    _snapshot(db, acct, year_end, 11000.00)
    db.commit()

    totals = _perf(db, hh, start=year_start, end=year_end)["metrics"]["totals"]
    assert totals["money_weighted_return"] == pytest.approx(0.10, abs=0.005)
    assert totals["annualized_return"] == pytest.approx(0.10, abs=0.005)


def test_money_weighted_return_accounts_for_midyear_deposit(db):
    hh = _household(db)
    acct = _account(db, hh)
    year_start = date(2026, 1, 1)
    year_end = date(2026, 12, 31)
    _snapshot(db, acct, year_start, 10000.00)
    _snapshot(db, acct, year_end, 21000.00)
    _itxn(db, hh, acct, day=date(2026, 7, 1), type_="contribution", amount=10000.00)
    db.commit()

    totals = _perf(db, hh, start=year_start, end=year_end)["metrics"]["totals"]
    # A deposit is not profit: the gain is 1000. Because half the money was only
    # invested for six months, the money-weighted rate (6.7%) is well below the
    # portfolio's 10% price return — that is the whole point of reporting both.
    assert totals["net_contributions"] == 10000.00
    assert totals["gain"] == 1000.00
    assert totals["time_weighted_return"] == pytest.approx(0.10, abs=0.005)
    assert totals["money_weighted_return"] == pytest.approx(0.067, abs=0.005)


def test_single_snapshot_window_is_flagged_not_faked(db):
    hh = _household(db)
    acct = _account(db, hh)
    _snapshot(db, acct, END, 5000.00)
    db.commit()

    result = _perf(db, hh)
    account = result["metrics"]["accounts"][0]
    assert account["start_value"] is None
    assert account["gain"] is None
    assert account["time_weighted_return"] is None
    assert result["metrics"]["totals"]["time_weighted_return"] is None


# ---------------------------------------------------------------------------
# Scope and plumbing
# ---------------------------------------------------------------------------

def test_non_investment_accounts_are_out_of_scope(db):
    hh = _household(db)
    checking = _account(db, hh, name="Checking", type_="checking")
    _snapshot(db, checking, START, 5000.00)
    _snapshot(db, checking, END, 6000.00)
    db.commit()

    metrics = _perf(db, hh)["metrics"]
    assert metrics["accounts"] == []
    assert metrics["totals"]["end_value"] == 0.0
    assert metrics["positions"] == []


def test_other_household_portfolio_is_not_visible(db):
    hh = _household(db, "A")
    other = _household(db, "B")
    mine = _account(db, hh)
    theirs = _account(db, other)
    _snapshot(db, mine, START, 1000.00)
    _snapshot(db, mine, END, 1100.00)
    _snapshot(db, theirs, START, 9000.00)
    _snapshot(db, theirs, END, 9500.00)
    db.commit()

    metrics = _perf(db, hh)["metrics"]
    assert metrics["totals"]["end_value"] == 1100.00


def test_endpoint_and_dashboard_expose_performance(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    account = client.post(
        "/api/accounts",
        headers=headers,
        json={"name": "Brokerage", "type": "brokerage", "current_balance": 0},
    ).json()

    response = client.get("/api/analytics/investment-performance")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "calculate_investment_performance"
    assert body["included_accounts"][0]["id"] == account["id"]
    assert "totals" in body["metrics"]

    dashboard = client.get("/api/dashboard/investments").json()
    assert dashboard["performance"]["name"] == "calculate_investment_performance"
    assert "performance" in dashboard["methodology"]


def test_cost_basis_survives_a_narrower_window(db):
    """Basis is state, not a period figure: a buy before the window still counts."""
    hh = _household(db)
    acct = _account(db, hh)
    sec = _security(db, hh)
    _snapshot(db, acct, START, 1000)
    _snapshot(db, acct, END, 2000)
    _itxn(db, hh, acct, day=date(2025, 6, 1), type_="buy", security=sec, quantity=10, price=100, amount=-1000)
    _holding(db, acct, sec, END, quantity=10, price=200, market_value=2000)

    m = _perf(db, hh)["metrics"]
    pos = m["positions"][0]
    assert pos["basis_known"] is True
    assert pos["cost_basis"] == 1000.0
    assert pos["quantity"] == 10.0
    assert pos["unrealized_gain"] == 1000.0


def test_realized_gain_and_income_stay_inside_the_window(db):
    hh = _household(db)
    acct = _account(db, hh)
    sec = _security(db, hh)
    _snapshot(db, acct, START, 1000)
    _snapshot(db, acct, END, 1500)
    _itxn(db, hh, acct, day=date(2025, 6, 1), type_="buy", security=sec, quantity=10, price=100, amount=-1000)
    _itxn(db, hh, acct, day=date(2025, 7, 1), type_="sell", security=sec, quantity=2, price=150, amount=300)
    _itxn(db, hh, acct, day=date(2025, 8, 1), type_="dividend", security=sec, amount=25)
    _holding(db, acct, sec, END, quantity=8, price=180, market_value=1440)

    pos = _perf(db, hh)["metrics"]["positions"][0]
    assert pos["quantity"] == 8.0
    assert pos["cost_basis"] == 800.0
    assert pos["realized_gain"] == 0.0
    assert pos["income"] == 0.0


def test_held_security_without_transactions_still_appears(db):
    """A legacy holding or money-market sweep has value but no recorded purchase."""
    hh = _household(db)
    acct = _account(db, hh)
    sec = _security(db, hh, ticker="VMFXX", name="Federal Money Market", asset_class="cash")
    _snapshot(db, acct, START, 1000)
    _snapshot(db, acct, END, 2200)
    _holding(db, acct, sec, END, quantity=1200, price=1, market_value=1200)

    m = _perf(db, hh)["metrics"]
    assert len(m["positions"]) == 1
    pos = m["positions"][0]
    assert pos["basis_known"] is False
    assert pos["cost_basis"] is None
    assert pos["market_value"] == 1200.0
    assert pos["unrealized_gain"] is None
    assert m["position_totals"]["positions_without_basis"] == 1
    assert any("no recorded purchase" in c for c in _perf(db, hh)["caveats"])


def test_allocation_does_not_double_count_holdings_in_the_balance(db):
    hh = _household(db)
    acct = _account(db, hh)
    sec = _security(db, hh)
    _snapshot(db, acct, END, 2000)  # balance already includes the securities
    _holding(db, acct, sec, END, quantity=10, price=200, market_value=2000)

    alloc = analytics.calculate_asset_allocation(db, hh.id, as_of_date=END)["metrics"]
    assert alloc["total_investable_value"] == 2000.0
    assert alloc["uninvested_cash"] == 0.0
    assert alloc["allocation"][0]["asset_class"] == "us_equity"


def test_allocation_reports_only_the_uncovered_balance_as_cash(db):
    hh = _household(db)
    acct = _account(db, hh)
    sec = _security(db, hh)
    _snapshot(db, acct, END, 2500)
    _holding(db, acct, sec, END, quantity=10, price=200, market_value=2000)

    alloc = analytics.calculate_asset_allocation(db, hh.id, as_of_date=END)["metrics"]
    assert alloc["total_investable_value"] == 2500.0
    assert alloc["uninvested_cash"] == 500.0
    cash = [r for r in alloc["allocation"] if r["asset_class"] == "cash"][0]
    assert cash["market_value"] == 500.0
