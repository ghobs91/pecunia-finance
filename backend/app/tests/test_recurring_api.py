"""Recurring-rule confirmation flow: nothing becomes a rule without a user."""

import uuid
from datetime import date, timedelta

from app.models.accounts import FinancialAccount
from app.models.transactions import (
    Merchant,
    RecurringTransactionRule,
    Transaction,
)
from app.services.recurring import infer_frequency, next_expected_date
from app.tests.helpers import csrf_headers, register_bootstrap


def _context(client, db, *, months: int = 4, amount: float = -15.99, payee: str = "NETFLIX.COM"):
    """A checking account plus `months` monthly charges on the 12th."""
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    account = FinancialAccount(
        household_id=household_id, name="Everyday Checking", type="checking", current_balance=1000
    )
    merchant = Merchant(household_id=household_id, name=payee, normalized_name=payee.lower())
    db.add_all([account, merchant])
    db.flush()
    today = date.today()
    for i in range(months):
        db.add(
            Transaction(
                household_id=household_id,
                account_id=account.id,
                merchant_id=merchant.id,
                payee=payee,
                original_description=f"{payee} SUBSCRIPTION",
                amount=amount,
                posted_date=(today - timedelta(days=30 * i)).replace(day=12),
                status="posted",
                is_transfer=False,
            )
        )
    db.commit()
    return {"data": data, "household_id": household_id, "account": account, "merchant": merchant}


def test_frequency_inference_and_next_dates():
    today = date(2026, 1, 15)
    assert infer_frequency([today - timedelta(days=7 * i) for i in range(4)]) == "weekly"
    assert infer_frequency([today - timedelta(days=14 * i) for i in range(4)]) == "biweekly"
    assert infer_frequency([today - timedelta(days=30 * i) for i in range(4)]) == "monthly"
    assert infer_frequency([today - timedelta(days=91 * i) for i in range(3)]) == "quarterly"
    assert infer_frequency([today - timedelta(days=365 * i) for i in range(3)]) == "annually"
    assert infer_frequency([today]) is None
    assert next_expected_date(date(2026, 1, 31), "monthly", 31) == date(2026, 2, 28)
    assert next_expected_date(date(2026, 1, 5), "quarterly") == date(2026, 4, 5)


def test_overview_reports_candidates_without_creating_rules(client, db):
    ctx = _context(client, db)
    payload = client.get("/api/recurring").json()
    assert len(payload["candidates"]) == 1
    candidate = payload["candidates"][0]
    assert candidate["name"] == "NETFLIX.COM"
    assert candidate["distinct_months"] == 4
    assert candidate["suggested_frequency"] == "monthly"
    assert payload["rules"] == []
    # Detection must stay read-only: a candidate is not a rule.
    assert db.query(RecurringTransactionRule).count() == 0


def test_confirm_candidate_creates_rule_and_links_history(client, db):
    ctx = _context(client, db)
    candidate = client.get("/api/recurring").json()["candidates"][0]
    r = client.post(
        "/api/recurring/rules",
        json={
            "account_id": str(ctx["account"].id),
            "merchant_id": str(ctx["merchant"].id),
            "name": "NETFLIX.COM",
            "expected_amount": -15.99,
            "frequency": "monthly",
            "category_id": None,
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["source"] == "user"
    assert body["confidence"] == 1.0
    assert body["frequency"] == "monthly"
    assert body["account_name"] == "Everyday Checking"
    assert body["last_matched_date"] is not None
    assert body["next_expected_date"] is not None
    assert body["status"] in (None, "overdue", "stale")

    rule = db.get(RecurringTransactionRule, uuid.UUID(body["id"]))
    assert float(rule.expected_amount) == -15.99
    # History is linked so the refresh job can maintain the dates.
    linked = db.query(Transaction).filter(Transaction.recurring_rule_id == rule.id).count()
    assert linked == 4

    # The candidate is no longer offered, and the rule shows up in the list.
    after = client.get("/api/recurring").json()
    assert after["candidates"] == []
    assert len(after["rules"]) == 1
    assert candidate["name"] == after["rules"][0]["description_pattern"]


def test_duplicate_confirmation_is_rejected(client, db):
    ctx = _context(client, db)
    payload = {
        "account_id": str(ctx["account"].id),
        "merchant_id": str(ctx["merchant"].id),
        "name": "NETFLIX.COM",
        "expected_amount": -15.99,
        "frequency": "monthly",
    }
    assert client.post("/api/recurring/rules", json=payload).status_code == 201
    r = client.post("/api/recurring/rules", json=payload)
    assert r.status_code == 409
    assert "already exists" in r.json()["detail"]


def test_dismiss_hides_candidate_and_reactivation_restores_it(client, db):
    ctx = _context(client, db)
    candidate = client.get("/api/recurring").json()["candidates"][0]
    r = client.post(
        "/api/recurring/dismiss",
        json={
            "account_id": str(ctx["account"].id),
            "merchant_id": str(ctx["merchant"].id),
            "name": candidate["name"],
        },
    )
    assert r.status_code == 200, r.text
    dismissed = r.json()
    assert dismissed["is_active"] is False
    assert dismissed["source"] == "dismissed"
    assert dismissed["status"] == "dismissed"

    overview = client.get("/api/recurring").json()
    assert overview["candidates"] == []
    assert overview["dismissed_count"] == 1

    # Dismissing twice must not create a second row.
    client.post(
        "/api/recurring/dismiss",
        json={"account_id": str(ctx["account"].id), "merchant_id": str(ctx["merchant"].id), "name": candidate["name"]},
    )
    assert db.query(RecurringTransactionRule).count() == 1

    activated = client.post(f"/api/recurring/rules/{dismissed['id']}/activate")
    assert activated.status_code == 200
    assert activated.json()["is_active"] is True
    assert activated.json()["source"] == "user"
    # Now it is a confirmed rule again: still not a candidate, but for the good reason.
    overview = client.get("/api/recurring").json()
    assert overview["candidates"] == []
    assert overview["dismissed_count"] == 0


def test_dismissing_a_tracked_candidate_is_refused(client, db):
    ctx = _context(client, db)
    client.post(
        "/api/recurring/rules",
        json={
            "account_id": str(ctx["account"].id),
            "merchant_id": str(ctx["merchant"].id),
            "name": "NETFLIX.COM",
            "expected_amount": -15.99,
            "frequency": "monthly",
        },
    )
    r = client.post(
        "/api/recurring/dismiss",
        json={"account_id": str(ctx["account"].id), "merchant_id": str(ctx["merchant"].id), "name": "NETFLIX.COM"},
    )
    assert r.status_code == 409
    assert "already tracked" in r.json()["detail"]
    # No stray dismissed row was created.
    assert db.query(RecurringTransactionRule).count() == 1


def test_update_rule_recomputes_next_date_and_delete_unlinks(client, db):
    ctx = _context(client, db)
    created = client.post(
        "/api/recurring/rules",
        json={
            "account_id": str(ctx["account"].id),
            "merchant_id": str(ctx["merchant"].id),
            "name": "NETFLIX.COM",
            "expected_amount": -15.99,
            "frequency": "monthly",
        },
    ).json()
    rule = db.get(RecurringTransactionRule, uuid.UUID(created["id"]))
    first_next = rule.next_expected_date
    r = client.patch(
        f"/api/recurring/rules/{created['id']}",
        json={"expected_amount": -17.99, "frequency": "annually"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["expected_amount"] == -17.99
    assert body["frequency"] == "annually"
    assert date.fromisoformat(body["next_expected_date"]) != first_next

    assert client.delete(f"/api/recurring/rules/{created['id']}").status_code == 200
    assert db.query(RecurringTransactionRule).count() == 0
    assert db.query(Transaction).filter(Transaction.recurring_rule_id.isnot(None)).count() == 0


def test_paused_rule_stops_showing_as_candidate(client, db):
    ctx = _context(client, db)
    created = client.post(
        "/api/recurring/rules",
        json={
            "account_id": str(ctx["account"].id),
            "merchant_id": str(ctx["merchant"].id),
            "name": "NETFLIX.COM",
            "expected_amount": -15.99,
            "frequency": "monthly",
        },
    ).json()
    paused = client.patch(f"/api/recurring/rules/{created['id']}", json={"is_active": False})
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"
    overview = client.get("/api/recurring").json()
    # A paused rule already answers the candidate: it is not offered again, and
    # it is not counted as dismissed either.
    assert overview["candidates"] == []
    assert overview["dismissed_count"] == 0


def test_candidate_facts_prefill(client, db):
    ctx = _context(client, db)
    r = client.get(f"/api/recurring/candidates/{ctx['account'].id}/NETFLIX.COM/facts")
    assert r.status_code == 200
    body = r.json()
    assert body["transaction_count"] == 4
    assert body["average_amount"] == -15.99
    assert body["suggested_frequency"] == "monthly"
    assert body["suggested_day_of_month"] == 12
    assert body["last_date"] is not None


def test_writes_require_csrf_and_are_household_scoped(client, db):
    ctx = _context(client, db)
    payload = {
        "account_id": str(ctx["account"].id),
        "merchant_id": str(ctx["merchant"].id),
        "name": "NETFLIX.COM",
        "expected_amount": -15.99,
        "frequency": "monthly",
    }
    client.headers.pop("X-CSRF-Token", None)
    assert client.post("/api/recurring/rules", json=payload).status_code == 403

    # A rule created in another household is invisible.
    client.cookies.clear()
    other = register_bootstrap(client, email="other@example.com")
    client.headers.update(csrf_headers(client, other))
    assert client.get("/api/recurring").json()["rules"] == []
    assert client.post("/api/recurring/rules", json=payload).status_code == 404


def test_next_expected_date_can_be_set_by_hand(db, client):
    """A moved charge needs a hand-set date, and the cadence must not overwrite it."""
    from datetime import timedelta

    data = register_bootstrap(client)
    headers = csrf_headers(client, data)
    account = client.post(
        "/api/accounts", json={"name": "Checking", "type": "checking"}, headers=headers
    ).json()
    rule = client.post(
        "/api/rules-placeholder" if False else "/api/recurring/rules",
        json={"account_id": account["id"], "name": "RENT", "expected_amount": -1400,
              "frequency": "monthly", "day_of_month": 1},
        headers=headers,
    ).json()

    pinned = (date.today() + timedelta(days=3)).isoformat()
    response = client.patch(
        f"/api/recurring/rules/{rule['id']}", json={"next_expected_date": pinned}, headers=headers
    )
    assert response.status_code == 200, response.text
    assert response.json()["next_expected_date"] == pinned

    # Changing the cadence recomputes the date only when none was supplied.
    again = client.patch(
        f"/api/recurring/rules/{rule['id']}", json={"frequency": "weekly"}, headers=headers
    ).json()
    assert again["next_expected_date"] != pinned

    pinned2 = (date.today() + timedelta(days=5)).isoformat()
    both = client.patch(
        f"/api/recurring/rules/{rule['id']}",
        json={"frequency": "biweekly", "next_expected_date": pinned2},
        headers=headers,
    ).json()
    assert both["next_expected_date"] == pinned2
