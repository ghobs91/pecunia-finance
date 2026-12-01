"""Budgets: CRUD and month-scoped status against real spending."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from app import analytics
from app.models.accounts import FinancialAccount
from app.models.entities import Household
from app.models.planning import Budget
from app.models.transactions import Category, Transaction, TransactionSplit
from app.tests.helpers import csrf_headers, login, register_bootstrap

MONTH = date(2026, 5, 1)
TODAY = date(2026, 5, 20)


def _household(db, name="Budgeter") -> Household:
    hh = Household(name=name, currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh) -> FinancialAccount:
    a = FinancialAccount(household_id=hh.id, name="Checking", type="checking", current_balance=0)
    db.add(a)
    db.flush()
    return a


def _category(db, hh, name, kind="expense") -> Category:
    c = Category(household_id=hh.id, name=name, kind=kind)
    db.add(c)
    db.flush()
    return c


def _txn(db, hh, acct, *, day, amount, category=None, status="posted"):
    db.add(
        Transaction(
            household_id=hh.id,
            account_id=acct.id,
            category_id=category.id if category else None,
            posted_date=day,
            amount=Decimal(str(amount)),
            status=status,
        )
    )
    db.flush()


def _status(db, hh, month=MONTH):
    return analytics.calculate_budget_status(db, hh.id, month=month)


def test_category_budget_measures_only_that_category(db):
    hh = _household(db)
    acct = _account(db, hh)
    groceries = _category(db, hh, "Groceries")
    dining = _category(db, hh, "Dining Out")
    db.add(Budget(household_id=hh.id, category_id=groceries.id, name="Groceries", amount=400))
    db.flush()
    _txn(db, hh, acct, day=date(2026, 5, 3), amount=-120, category=groceries)
    _txn(db, hh, acct, day=date(2026, 5, 9), amount=-80.50, category=groceries)
    _txn(db, hh, acct, day=date(2026, 5, 9), amount=-60, category=dining)

    m = _status(db, hh)["metrics"]
    row = m["budgets"][0]
    assert row["name"] == "Groceries"
    assert row["spent"] == 200.50
    assert row["remaining"] == 199.50
    assert row["amount"] == 400.0
    assert row["status"] in ("on_track", "watch")
    assert row["is_overall"] is False
    # Dining Out is spend with no budget, so it shows up as unbudgeted.
    names = [u["name"] for u in m["unbudgeted"]]
    assert "Dining Out" in names
    assert "Groceries" not in names


def test_transfers_and_pending_transactions_do_not_count(db):
    hh = _household(db)
    acct = _account(db, hh)
    groceries = _category(db, hh, "Groceries")
    transfer = _category(db, hh, "Internal Transfer", kind="transfer")
    db.add(Budget(household_id=hh.id, category_id=groceries.id, name="Groceries", amount=300))
    db.flush()
    _txn(db, hh, acct, day=date(2026, 5, 4), amount=-100, category=groceries)
    _txn(db, hh, acct, day=date(2026, 5, 5), amount=-500, category=transfer)
    _txn(db, hh, acct, day=date(2026, 5, 6), amount=-900, category=groceries, status="pending")

    row = _status(db, hh)["metrics"]["budgets"][0]
    assert row["spent"] == 100.0


def test_over_budget_is_flagged(db):
    hh = _household(db)
    acct = _account(db, hh)
    groceries = _category(db, hh, "Groceries")
    db.add(Budget(household_id=hh.id, category_id=groceries.id, name="Groceries", amount=100))
    db.flush()
    _txn(db, hh, acct, day=date(2026, 5, 4), amount=-150, category=groceries)

    m = _status(db, hh)["metrics"]
    row = m["budgets"][0]
    assert row["status"] == "over"
    assert row["remaining"] == -50.0
    assert m["over_count"] == 1


def test_overall_budget_uses_total_spending(db):
    hh = _household(db)
    acct = _account(db, hh)
    groceries = _category(db, hh, "Groceries")
    dining = _category(db, hh, "Dining Out")
    db.add(Budget(household_id=hh.id, category_id=None, name="All spending", amount=1000))
    db.flush()
    _txn(db, hh, acct, day=date(2026, 5, 4), amount=-120, category=groceries)
    _txn(db, hh, acct, day=date(2026, 5, 6), amount=-80, category=dining)

    m = _status(db, hh)["metrics"]
    row = m["budgets"][0]
    assert row["is_overall"] is True
    assert row["spent"] == 200.0
    assert m["has_overall_budget"] is True
    assert m["spent_against_budgets"] == 200.0


def test_month_scope_ignores_other_months(db):
    hh = _household(db)
    acct = _account(db, hh)
    groceries = _category(db, hh, "Groceries")
    db.add(Budget(household_id=hh.id, category_id=groceries.id, name="Groceries", amount=400))
    db.flush()
    _txn(db, hh, acct, day=date(2026, 4, 28), amount=-999, category=groceries)
    _txn(db, hh, acct, day=date(2026, 5, 2), amount=-50, category=groceries)
    _txn(db, hh, acct, day=date(2026, 6, 1), amount=-777, category=groceries)

    row = _status(db, hh)["metrics"]["budgets"][0]
    assert row["spent"] == 50.0


def test_pace_and_projection_only_matter_for_the_open_month(db):
    hh = _household(db)
    acct = _account(db, hh)
    groceries = _category(db, hh, "Groceries")
    db.add(Budget(household_id=hh.id, category_id=groceries.id, name="Groceries", amount=310))
    db.flush()

    today = analytics.budgets.today_utc()
    this_month = today.replace(day=1)
    _txn(db, hh, acct, day=this_month, amount=-100, category=groceries)

    m = _status(db, hh, month=this_month)["metrics"]
    row = m["budgets"][0]
    elapsed = m["days_elapsed"]
    assert m["is_current_month"] is True
    assert row["pace"] == pytest.approx(310 * elapsed / m["days_in_month"], abs=0.01)
    assert row["spent"] == 100.0
    assert row["projected_spend"] == pytest.approx(100 * m["days_in_month"] / elapsed, abs=0.01)

    last_month = (this_month - timedelta(days=1)).replace(day=1)
    closed = _status(db, hh, month=last_month)["metrics"]
    assert closed["is_current_month"] is False
    assert closed["days_elapsed"] == closed["days_in_month"]
    assert closed["budgets"][0]["spent"] == 0.0


def test_splits_are_counted_at_their_split_amounts(db):
    hh = _household(db)
    acct = _account(db, hh)
    groceries = _category(db, hh, "Groceries")
    household = _category(db, hh, "Household")
    db.add(Budget(household_id=hh.id, category_id=groceries.id, name="Groceries", amount=400))
    db.flush()
    txn = Transaction(
        household_id=hh.id,
        account_id=acct.id,
        posted_date=date(2026, 5, 8),
        amount=Decimal("-100"),
        status="posted",
    )
    db.add(txn)
    db.flush()
    db.add_all(
        [
            TransactionSplit(transaction_id=txn.id, category_id=groceries.id, amount=Decimal("-60")),
            TransactionSplit(transaction_id=txn.id, category_id=household.id, amount=Decimal("-40")),
        ]
    )
    db.flush()

    assert _status(db, hh)["metrics"]["budgets"][0]["spent"] == 60.0


def test_inactive_budget_is_ignored(db):
    hh = _household(db)
    groceries = _category(db, hh, "Groceries")
    db.add(
        Budget(
            household_id=hh.id,
            category_id=groceries.id,
            name="Groceries",
            amount=400,
            is_active=False,
        )
    )
    db.flush()
    assert _status(db, hh)["metrics"]["budgets"] == []
    assert any("No budgets are set" in c for c in _status(db, hh)["caveats"])


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def _budget_payload(db, client, data, name="Groceries", amount=400):
    cats = client.get("/api/categories").json()
    category = next(c for c in cats if c["name"] == name)
    return {"category_id": category["id"], "amount": amount}


def test_budget_crud_through_the_api(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    payload = _budget_payload(db, client, data)

    created = client.post("/api/budgets", json=payload, headers=headers)
    assert created.status_code == 201, created.text
    budget = created.json()
    assert budget["name"] == "Groceries"
    assert budget["category_name"] == "Groceries"
    assert budget["amount"] == 400.0

    duplicate = client.post("/api/budgets", json=payload, headers=headers)
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json()["detail"]

    no_csrf = client.post("/api/budgets", json={"amount": 10}, headers={})
    assert no_csrf.status_code == 403

    updated = client.patch(f"/api/budgets/{budget['id']}", json={"amount": 450}, headers=headers)
    assert updated.status_code == 200
    assert updated.json()["amount"] == 450.0

    listed = client.get("/api/budgets").json()
    assert len(listed) == 1

    removed = client.delete(f"/api/budgets/{budget['id']}", headers=headers)
    assert removed.status_code == 200
    assert client.get("/api/budgets").json() == []


def test_overall_budget_gets_a_default_name(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    created = client.post("/api/budgets", json={"amount": 2500}, headers=headers)
    assert created.status_code == 201
    assert created.json()["name"] == "All spending"
    assert created.json()["category_id"] is None


def test_status_endpoint_reports_spending_for_the_month(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    payload = _budget_payload(db, client, data, name="Groceries", amount=400)
    client.post("/api/budgets", json=payload, headers=headers)

    acct = client.post(
        "/api/accounts", json={"name": "Checking", "type": "checking"}, headers=headers
    ).json()
    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    today = date.today()
    # Transactions have no creation endpoint (they arrive through imports), so
    # the row is written directly and the API is asked to report on it.
    db.add(
        Transaction(
            household_id=UUID(data["user"]["household_id"]),
            account_id=UUID(acct["id"]),
            category_id=UUID(cats["Groceries"]),
            posted_date=today,
            amount=Decimal("-75.25"),
            status="posted",
        )
    )
    db.commit()

    status = client.get("/api/budgets/status")
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["name"] == "calculate_budget_status"
    row = body["metrics"]["budgets"][0]
    assert row["spent"] == 75.25
    assert body["metrics"]["month"] == today.replace(day=1).isoformat()


def _become_another_household(client, data) -> dict:
    """Registering while logged in invites a member, so sign out first."""
    client.post("/api/auth/logout", headers=csrf_headers(client, data))
    return register_bootstrap(client, email="other@example.com", password="other-horse-battery")


def test_budget_cannot_reference_another_households_category(client, db):
    data = register_bootstrap(client)

    _become_another_household(client, data)
    foreign = client.get("/api/categories").json()[0]["id"]
    back = login(client, "owner@example.com", "correct-horse-battery")
    response = client.post(
        "/api/budgets",
        json={"category_id": foreign, "amount": 100},
        headers=csrf_headers(client, back),
    )
    assert response.status_code == 404


def test_budgets_are_scoped_to_the_household(client, db):
    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    payload = _budget_payload(db, client, data)
    client.post("/api/budgets", json=payload, headers=headers)

    _become_another_household(client, data)
    assert client.get("/api/budgets").json() == []
    assert client.get("/api/budgets/status").json()["metrics"]["budgets"] == []
