"""Alerts: every rule fires on its own evidence, and nothing fires on noise."""

from datetime import date, timedelta
from decimal import Decimal

from app import analytics
from app.models.accounts import FinancialAccount
from app.models.entities import Household
from app.models.planning import Budget, FinancialGoal
from app.models.transactions import Category, Transaction
from app.tests.helpers import csrf_headers, register_bootstrap

TODAY = date.today()


def _household(db, name="Alert House") -> Household:
    hh = Household(name=name, currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh, name="Checking", balance=1000) -> FinancialAccount:
    acct = FinancialAccount(
        household_id=hh.id, name=name, type="checking", current_balance=Decimal(str(balance))
    )
    db.add(acct)
    db.flush()
    return acct


def _category(db, hh, name, kind="expense") -> Category:
    cat = Category(household_id=hh.id, name=name, kind=kind)
    db.add(cat)
    db.flush()
    return cat


def _txn(db, hh, acct, *, days_ago=1, amount, category=None, payee="MERCHANT", status="posted",
         posted_date=None):
    txn = Transaction(
        household_id=hh.id,
        account_id=acct.id,
        category_id=category.id if category else None,
        posted_date=posted_date or (TODAY - timedelta(days=days_ago)),
        amount=Decimal(str(amount)),
        payee=payee,
        status=status,
    )
    db.add(txn)
    db.flush()
    return txn


def _alerts(db, hh):
    return analytics.generate_alerts(db, hh.id, as_of=TODAY)


def _kinds(payload):
    return [a["kind"] for a in payload["metrics"]["alerts"]]


def test_no_transactions_is_reported_as_an_alert(db):
    hh = _household(db)
    payload = _alerts(db, hh)
    assert _kinds(payload) == ["no_transactions"]
    assert payload["metrics"]["counts"]["medium"] == 1


def test_stale_import_is_flagged_with_the_real_date(db):
    hh = _household(db)
    acct = _account(db, hh)
    _txn(db, hh, acct, days_ago=40, amount=-20)

    alert = next(a for a in _alerts(db, hh)["metrics"]["alerts"] if a["kind"] == "stale_data")
    assert alert["severity"] == "low"
    assert alert["evidence"]["days"] == 40
    assert alert["date"] == (TODAY - timedelta(days=40)).isoformat()


def test_fresh_data_does_not_produce_a_staleness_alert(db):
    hh = _household(db)
    acct = _account(db, hh)
    _txn(db, hh, acct, days_ago=2, amount=-20)
    assert "stale_data" not in _kinds(_alerts(db, hh))


def test_over_budget_alert_carries_the_numbers(db):
    hh = _household(db)
    acct = _account(db, hh)
    cat = _category(db, hh, "Groceries")
    db.add(Budget(household_id=hh.id, category_id=cat.id, name="Groceries", amount=100))
    db.flush()
    _txn(db, hh, acct, days_ago=2, amount=-160, category=cat)

    alert = next(a for a in _alerts(db, hh)["metrics"]["alerts"] if a["kind"] == "budget_over")
    assert alert["severity"] == "high"
    assert alert["title"] == "Groceries is over budget"
    assert alert["amount"] == 60.0
    assert "160.00" in alert["detail"] and "100.00" in alert["detail"]


def test_ahead_of_pace_alert_is_medium(db):
    hh = _household(db)
    acct = _account(db, hh)
    cat = _category(db, hh, "Dining Out")
    db.add(Budget(household_id=hh.id, category_id=cat.id, name="Dining Out", amount=900))
    db.flush()
    # Fixed mid-month date: 20 of 31 days elapsed, so pace is 900 * 20/31 = 580.65 and the
    # watch threshold is 667.75. Spending 800 is ahead of pace but still under the cap.
    _txn(db, hh, acct, posted_date=date(2026, 5, 5), amount=-800, category=cat)

    payload = analytics.generate_alerts(db, hh.id, as_of=date(2026, 5, 20))
    alert = next(a for a in payload["metrics"]["alerts"] if a["kind"] == "budget_pace")
    assert alert["severity"] == "medium"
    assert alert["evidence"]["projected_spend"] > 900


def test_duplicate_charge_is_detected(db):
    hh = _household(db)
    acct = _account(db, hh)
    _txn(db, hh, acct, days_ago=6, amount=-19.99, payee="SPOTIFY USA")
    _txn(db, hh, acct, days_ago=4, amount=-19.99, payee="SPOTIFY USA")

    alert = next(a for a in _alerts(db, hh)["metrics"]["alerts"] if a["kind"] == "duplicate_charge")
    assert alert["amount"] == 19.99
    assert len(alert["evidence"]["transaction_ids"]) == 2


def test_equal_amounts_far_apart_are_not_duplicates(db):
    hh = _household(db)
    acct = _account(db, hh)
    _txn(db, hh, acct, days_ago=45, amount=-15.99, payee="NETFLIX.COM")
    _txn(db, hh, acct, days_ago=15, amount=-15.99, payee="NETFLIX.COM")
    assert "duplicate_charge" not in _kinds(_alerts(db, hh))


def test_overdue_goal_alert(db):
    hh = _household(db)
    acct = _account(db, hh, name="Savings", balance=500)
    db.add(
        FinancialGoal(
            household_id=hh.id,
            name="Emergency fund",
            target_amount=Decimal("5000"),
            target_date=TODAY - timedelta(days=10),
            account_id=acct.id,
        )
    )
    db.flush()
    _txn(db, hh, acct, days_ago=1, amount=50)

    alert = next(a for a in _alerts(db, hh)["metrics"]["alerts"] if a["kind"] == "goal_overdue")
    assert alert["severity"] == "medium"
    assert alert["amount"] == 4500.0


def test_behind_goal_alert(db):
    hh = _household(db)
    acct = _account(db, hh, name="Savings", balance=1000)
    db.add(
        FinancialGoal(
            household_id=hh.id,
            name="Japan trip",
            target_amount=Decimal("12000"),
            target_date=TODAY + timedelta(days=365),
            account_id=acct.id,
        )
    )
    db.flush()
    for month in range(6):
        _txn(db, hh, acct, days_ago=30 * month + 2, amount=50, payee="TRANSFER IN")

    alert = next(a for a in _alerts(db, hh)["metrics"]["alerts"] if a["kind"] == "goal_behind")
    assert alert["severity"] == "low"
    assert alert["amount"] > 0


def test_alerts_are_ranked_by_severity(db):
    hh = _household(db)
    acct = _account(db, hh)
    cat = _category(db, hh, "Groceries")
    db.add(Budget(household_id=hh.id, category_id=cat.id, name="Groceries", amount=50))
    db.flush()
    _txn(db, hh, acct, days_ago=40, amount=-160, category=cat)  # over budget + stale data

    severities = [a["severity"] for a in _alerts(db, hh)["metrics"]["alerts"]]
    assert severities == sorted(severities, key=lambda s: {"high": 0, "medium": 1, "low": 2}[s])


def test_unusual_charge_is_flagged_with_its_sigma(db):
    hh = _household(db)
    acct = _account(db, hh)
    cat = _category(db, hh, "Shopping")
    # A real baseline of small purchases, then one outlier. Twenty baseline rows matter:
    # with only a handful, a single outlier inflates the mean and std enough to hide itself.
    baseline = (18, 20, 22, 19, 21, 20, 20, 21, 19, 20, 22, 18, 20, 21, 20, 19, 21, 20, 20, 19)
    for amount, age in zip(baseline, range(0, 200, 10)):
        _txn(db, hh, acct, days_ago=200 - age, amount=-amount, category=cat, payee="CORNER SHOP")
    _txn(db, hh, acct, days_ago=3, amount=-400, category=cat, payee="CORNER SHOP")

    payload = _alerts(db, hh)
    assert "unusual_transaction" in _kinds(payload)
    alert = next(a for a in payload["metrics"]["alerts"] if a["kind"] == "unusual_transaction")
    assert alert["amount"] == 400.0
    assert "σ" in alert["detail"]


def test_alert_endpoint_returns_the_envelope_and_is_scoped(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    response = client.get("/api/alerts")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "generate_alerts"
    # A brand-new household has nothing to alert about except the empty import.
    assert [a["kind"] for a in body["metrics"]["alerts"]] == ["no_transactions"]
    assert set(body["metrics"]["counts"]) == {"high", "medium", "low"}

    client.post("/api/auth/logout", headers=headers)
    other = register_bootstrap(client, email="other@example.com", password="other-horse-battery")
    acct = client.post(
        "/api/accounts", json={"name": "Theirs", "type": "checking"}, headers=csrf_headers(client, other)
    )
    assert acct.status_code == 201
    # The other household's alerts say nothing about the first household's budget-free state.
    assert [a["kind"] for a in client.get("/api/alerts").json()["metrics"]["alerts"]] == ["no_transactions"]
