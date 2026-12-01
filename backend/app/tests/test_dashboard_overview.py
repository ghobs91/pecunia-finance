"""The overview bundle must obey the selected range everywhere.

Balances used to be "as of today" regardless of the picker, because the
endpoint called the analytics without a date. That made a past range look like
a full report while the top of the page showed today's net worth.
"""

import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.analytics.base import today_utc
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.transactions import Transaction
from app.tests.helpers import csrf_headers, register_bootstrap


def _seed(db, household_id):
    account = FinancialAccount(
        household_id=household_id, name="Checking", type="checking", current_balance=1000
    )
    db.add(account)
    db.flush()
    for day, amount, balance in (
        (date(2026, 1, 31), 1000, 1000),
        (date(2026, 2, 28), 500, 1500),
        (date(2026, 3, 31), 0, 1500),
    ):
        db.add(
            AccountBalanceSnapshot(
                account_id=account.id, as_of_date=day, balance=Decimal(balance)
            )
        )
    db.add(
        Transaction(
            household_id=household_id,
            account_id=account.id,
            posted_date=date(2026, 3, 15),
            amount=Decimal("500"),
            status="posted",
        )
    )
    db.commit()
    return account


def test_overview_balances_follow_the_selected_range(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    _seed(db, household_id)

    today = today_utc()
    recent = client.get(
        f"/api/dashboard/overview?start={(today - timedelta(days=30)).isoformat()}"
        f"&end={today.isoformat()}"
    ).json()
    assert recent["as_of"] == today.isoformat()
    assert recent["balances_are_historical"] is False

    past = client.get("/api/dashboard/overview?start=2026-01-01&end=2026-02-28").json()
    assert past["as_of"] == "2026-02-28"
    assert past["balances_are_historical"] is True
    # February's snapshot is 1,500, not today's balance.
    assert past["total_assets"]["total_assets"] == 1500
    assert past["cash_available"] == 1500
    assert past["period"] == {"start": "2026-01-01", "end": "2026-02-28"}
