"""Goal progress: measured from the linked account, never guessed."""

from datetime import date, timedelta
from decimal import Decimal

from app import analytics
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household
from app.models.planning import FinancialGoal
from app.models.transactions import Transaction
from app.tests.helpers import csrf_headers, login, register_bootstrap

TODAY = date.today()


def _household(db, name="Saver") -> Household:
    hh = Household(name=name, currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh, name="High Yield Savings", balance=0) -> FinancialAccount:
    acct = FinancialAccount(
        household_id=hh.id, name=name, type="savings", current_balance=Decimal(str(balance))
    )
    db.add(acct)
    db.flush()
    return acct


def _goal(db, hh, **kwargs) -> FinancialGoal:
    goal = FinancialGoal(
        household_id=hh.id,
        name=kwargs.pop("name", "Emergency fund"),
        target_amount=kwargs.pop("target_amount", Decimal("10000")),
        **kwargs,
    )
    db.add(goal)
    db.flush()
    return goal


def _deposit(db, hh, acct, *, days_ago, amount):
    db.add(
        Transaction(
            household_id=hh.id,
            account_id=acct.id,
            posted_date=TODAY - timedelta(days=days_ago),
            amount=Decimal(str(amount)),
            status="posted",
        )
    )
    db.flush()


def _rows(db, hh):
    return {r["name"]: r for r in analytics.calculate_goal_progress(db, hh.id, as_of=TODAY)["metrics"]["goals"]}


def test_progress_uses_the_linked_account_balance(db):
    hh = _household(db)
    acct = _account(db, hh, balance=4000)
    _goal(db, hh, account_id=acct.id)

    row = _rows(db, hh)["Emergency fund"]
    assert row["current_amount"] == 4000.0
    assert row["progress"] == 0.4
    assert row["remaining_amount"] == 6000.0
    assert row["account_name"] == "High Yield Savings"
    assert row["state"] == "no_deadline"


def test_snapshot_beats_a_stale_current_balance(db):
    hh = _household(db)
    acct = _account(db, hh, balance=9999)  # stale value nobody refreshed
    db.add(AccountBalanceSnapshot(account_id=acct.id, as_of_date=TODAY - timedelta(days=2), balance=Decimal("2500")))
    db.flush()
    _goal(db, hh, account_id=acct.id)

    assert _rows(db, hh)["Emergency fund"]["current_amount"] == 2500.0


def test_unlinked_goal_reports_no_progress(db):
    hh = _household(db)
    _goal(db, hh)

    payload = analytics.calculate_goal_progress(db, hh.id, as_of=TODAY)
    row = payload["metrics"]["goals"][0]
    assert row["account_id"] is None
    assert row["current_amount"] is None
    assert row["progress"] is None
    assert row["state"] == "not_linked"
    assert payload["metrics"]["unlinked_count"] == 1
    assert any("do not guess" in c or "does not guess" in c for c in payload["caveats"])


def test_reached_when_the_balance_passes_the_target(db):
    hh = _household(db)
    acct = _account(db, hh, balance=10500)
    _goal(db, hh, account_id=acct.id)

    row = _rows(db, hh)["Emergency fund"]
    assert row["state"] == "reached"
    assert row["progress"] == 1.05


def test_behind_when_recent_saving_misses_the_requirement(db):
    hh = _household(db)
    acct = _account(db, hh, balance=2000)
    _goal(db, hh, account_id=acct.id, target_date=TODAY + timedelta(days=365))
    # 100/month for six months = 600 net, far short of 8000/12 ≈ 667/month.
    for month in range(6):
        _deposit(db, hh, acct, days_ago=30 * month + 5, amount=100)

    row = _rows(db, hh)["Emergency fund"]
    assert row["state"] == "behind"
    assert row["required_monthly"] > (row["average_monthly_saving"] or 0)
    assert row["months_left"] is not None
    assert row["projected_completion"] is not None


def test_on_track_when_saving_covers_the_requirement(db):
    hh = _household(db)
    acct = _account(db, hh, balance=2000)
    _goal(db, hh, account_id=acct.id, target_date=TODAY + timedelta(days=365))
    for month in range(6):
        _deposit(db, hh, acct, days_ago=30 * month + 5, amount=900)

    row = _rows(db, hh)["Emergency fund"]
    assert row["state"] == "on_track"
    assert row["average_monthly_saving"] == 900.0
    assert row["required_monthly"] < 900


def test_outflows_count_against_the_average(db):
    hh = _household(db)
    acct = _account(db, hh, balance=1000)
    _goal(db, hh, account_id=acct.id, target_date=TODAY + timedelta(days=180))
    for month in range(6):
        _deposit(db, hh, acct, days_ago=30 * month + 5, amount=500)
        _deposit(db, hh, acct, days_ago=30 * month + 6, amount=-450)

    row = _rows(db, hh)["Emergency fund"]
    assert row["average_monthly_saving"] == 50.0
    assert row["state"] == "behind"


def test_inactive_goal_reports_its_own_status(db):
    hh = _household(db)
    acct = _account(db, hh, balance=4000)
    _goal(db, hh, account_id=acct.id, status="achieved")

    assert _rows(db, hh)["Emergency fund"]["state"] == "achieved"


def test_goal_without_a_target_reports_no_target(db):
    hh = _household(db)
    acct = _account(db, hh, balance=4000)
    _goal(db, hh, account_id=acct.id, target_amount=None)

    assert _rows(db, hh)["Emergency fund"]["state"] == "no_target"


def test_deadline_passed_is_not_a_zero_division(db):
    hh = _household(db)
    acct = _account(db, hh, balance=100)
    _goal(db, hh, account_id=acct.id, target_date=TODAY - timedelta(days=30))

    row = _rows(db, hh)["Emergency fund"]
    assert row["months_left"] == 0.0
    assert row["required_monthly"] is None
    assert row["state"] == "overdue"


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_goal_api_exposes_the_link_and_progress(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    acct = client.post(
        "/api/accounts",
        json={"name": "Vacation fund", "type": "savings", "current_balance": 1200},
        headers=headers,
    ).json()

    created = client.post(
        "/api/goals",
        json={"name": "Japan trip", "target_amount": 6000, "account_id": acct["id"]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    goal = created.json()
    assert goal["account_id"] == acct["id"]
    assert goal["account_name"] == "Vacation fund"

    progress = client.get("/api/goals/progress")
    assert progress.status_code == 200, progress.text
    row = progress.json()["metrics"]["goals"][0]
    assert row["name"] == "Japan trip"
    assert row["current_amount"] == 1200.0
    assert row["progress"] == 0.2

    unlinked = client.patch(f"/api/goals/{goal['id']}", json={"account_id": None}, headers=headers)
    assert unlinked.status_code == 200
    assert unlinked.json()["account_id"] is None
    assert client.get("/api/goals/progress").json()["metrics"]["goals"][0]["state"] == "not_linked"


def test_goal_cannot_link_another_households_account(client, db):
    data = register_bootstrap(client)
    acct = client.post(
        "/api/accounts", json={"name": "Mine", "type": "savings"}, headers=csrf_headers(client, data)
    ).json()

    client.post("/api/auth/logout", headers=csrf_headers(client, data))
    other = register_bootstrap(client, email="other@example.com", password="other-horse-battery")
    other_headers = csrf_headers(client, other)
    foreign_account = client.post(
        "/api/accounts", json={"name": "Theirs", "type": "savings"}, headers=other_headers
    ).json()

    response = client.post(
        "/api/goals",
        json={"name": "Steal", "target_amount": 100, "account_id": acct["id"]},
        headers=other_headers,
    )
    assert response.status_code == 404

    back = login(client, "owner@example.com", "correct-horse-battery")
    owner_headers = csrf_headers(client, back)
    goal = client.post(
        "/api/goals", json={"name": "Mine", "target_amount": 100}, headers=owner_headers
    ).json()
    patched = client.patch(
        f"/api/goals/{goal['id']}", json={"account_id": foreign_account["id"]}, headers=owner_headers
    )
    assert patched.status_code == 404


def test_goal_progress_is_scoped_to_the_household(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    client.post("/api/goals", json={"name": "Mine", "target_amount": 500}, headers=headers)

    client.post("/api/auth/logout", headers=headers)
    register_bootstrap(client, email="other@example.com", password="other-horse-battery")
    assert client.get("/api/goals").json() == []
    assert client.get("/api/goals/progress").json()["metrics"]["goals"] == []


def test_goal_writes_require_csrf(client, db):
    data = register_bootstrap(client)
    response = client.post("/api/goals", json={"name": "No token"}, headers={})
    assert response.status_code == 403
