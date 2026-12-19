"""Daily balance snapshots derived from transaction history."""

from datetime import date, timedelta
from decimal import Decimal

from app import analytics
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount
from app.models.entities import Household
from app.models.transactions import Transaction
from app.services.snapshots import backfill_daily_snapshots, balance_series, snapshot_today
from app.tests.helpers import csrf_headers, register_bootstrap

TODAY = date.today()


def _household(db, name="T") -> Household:
    hh = Household(name=name, currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _account(db, hh, name="Checking", type_="checking", balance=1000.0) -> FinancialAccount:
    a = FinancialAccount(household_id=hh.id, name=name, type=type_, current_balance=balance)
    db.add(a)
    db.flush()
    return a


def _txn(db, hh, acct, day, amount):
    t = Transaction(
        household_id=hh.id,
        account_id=acct.id,
        posted_date=day,
        amount=Decimal(str(amount)),
        status="posted",
    )
    db.add(t)
    db.flush()
    return t


def test_balance_series_walks_backwards_from_current_balance(db):
    hh = _household(db)
    acct = _account(db, hh, balance=1000.0)
    day0 = TODAY - timedelta(days=2)
    day1 = TODAY - timedelta(days=1)
    _txn(db, hh, acct, day0, 500)   # money came in two days ago
    _txn(db, hh, acct, day1, -200)  # and 200 went out yesterday
    db.commit()

    series = balance_series(db, acct, start=day0, end=TODAY)

    assert series[TODAY] == Decimal("1000")
    assert series[day1] == Decimal("1000")   # no flow today
    assert series[day0] == Decimal("1200")   # +200 undone
    # One day earlier than the window is not part of the series.
    assert (day0 - timedelta(days=1)) not in series


def test_balance_series_backs_out_flows_after_the_window(db):
    """current_balance is "now": a flow posted after `end` is removed from it."""
    hh = _household(db)
    acct = _account(db, hh, balance=100.0)
    yesterday = TODAY - timedelta(days=1)
    _txn(db, hh, acct, TODAY, 900)  # posted today, after the window end
    db.commit()

    series = balance_series(db, acct, start=yesterday, end=yesterday)
    assert series[yesterday] == Decimal("-800")


def test_snapshot_anchor_wins_over_current_balance(db):
    hh = _household(db)
    acct = _account(db, hh, balance=9999.0)  # stale number the user never updated
    today = TODAY
    yesterday = TODAY - timedelta(days=1)
    db.add(
        AccountBalanceSnapshot(
            account_id=acct.id, as_of_date=yesterday, balance=Decimal("500"), source="manual"
        )
    )
    _txn(db, hh, acct, today, 25)  # posted after the snapshot
    db.commit()

    series = balance_series(db, acct, start=yesterday, end=today)
    assert series[yesterday] == Decimal("500")
    assert series[today] == Decimal("525")  # snapshot rolled forward by the flow


def test_zero_current_balance_falls_back_to_the_ledger(db):
    """CSV imports never update current_balance, so 0 must not mean "flat zero"."""
    hh = _household(db)
    acct = _account(db, hh, balance=0.0)
    _txn(db, hh, acct, TODAY - timedelta(days=3), 800)
    _txn(db, hh, acct, TODAY - timedelta(days=1), -300)
    db.commit()

    summary = backfill_daily_snapshots(db, hh.id, days=5)
    assert summary["bases"] == {"ledger": 1}
    assert summary["warnings"] and "Checking" in summary["warnings"][0]

    rows = db.query(AccountBalanceSnapshot).order_by(AccountBalanceSnapshot.as_of_date).all()
    assert float(rows[-1].balance) == 500.0    # 800 - 300
    assert float(rows[0].balance) == 0.0       # nothing before the first deposit


def test_current_balance_anchor_is_reported_when_no_snapshot_exists(db):
    hh = _household(db)
    _account(db, hh, balance=250.0)
    db.commit()

    summary = backfill_daily_snapshots(db, hh.id, days=3)
    assert summary["bases"] == {"current_balance": 1}
    assert summary["warnings"] == []


def test_backfill_creates_one_snapshot_per_day_and_is_idempotent(db):
    hh = _household(db)
    _account(db, hh, balance=250.0)
    db.commit()

    first = backfill_daily_snapshots(db, hh.id, days=5)
    assert first["accounts"] == 1
    assert first["created"] == 5
    assert first["skipped"] == 0
    assert (first["end"] - first["start"]).days == 4

    second = backfill_daily_snapshots(db, hh.id, days=5)
    assert second["created"] == 0
    assert second["skipped"] == 5

    rows = db.query(AccountBalanceSnapshot).all()
    assert len(rows) == 5
    assert {r.source for r in rows} == {"derived"}


def test_backfill_never_overwrites_existing_snapshots(db):
    hh = _household(db)
    acct = _account(db, hh, balance=1000.0)
    manual = AccountBalanceSnapshot(
        account_id=acct.id, as_of_date=TODAY, balance=Decimal("42.00"), source="manual"
    )
    db.add(manual)
    db.commit()

    summary = backfill_daily_snapshots(db, hh.id, days=3)
    assert summary["created"] == 2  # yesterday and the day before
    assert summary["skipped"] == 1  # today's manual row is kept

    db.expire_all()
    kept = db.get(AccountBalanceSnapshot, manual.id)
    assert kept is not None
    assert kept.source == "manual"
    assert float(kept.balance) == 42.0


def test_backfill_skips_inactive_accounts(db):
    hh = _household(db)
    closed = _account(db, hh, name="Old card", type_="credit_card", balance=0.0)
    closed.is_active = False
    _account(db, hh, name="Checking", balance=10.0)
    db.commit()

    summary = backfill_daily_snapshots(db, hh.id, days=2)
    assert summary["accounts"] == 1

    account_ids = {row.account_id for row in db.query(AccountBalanceSnapshot).all()}
    assert closed.id not in account_ids


def test_snapshot_today_is_idempotent_per_day(db):
    hh = _household(db)
    _account(db, hh, balance=77.0)
    db.commit()

    first = snapshot_today(db)
    assert first["created"] == 1
    second = snapshot_today(db)
    assert second["created"] == 0

    row = db.query(AccountBalanceSnapshot).one()
    assert row.source == "job"
    assert float(row.balance) == 77.0


def test_backfill_gives_csv_households_a_net_worth_history(db):
    """End-to-end: history is empty before the backfill and populated after."""
    hh = _household(db)
    checking = _account(db, hh, name="Checking", balance=1500.0)
    _txn(db, hh, checking, TODAY - timedelta(days=40), 2000)
    _txn(db, hh, checking, TODAY - timedelta(days=10), -500)
    db.commit()

    before = analytics.calculate_net_worth_history(
        db, hh.id, start_date=TODAY - timedelta(days=60), end_date=TODAY, interval="monthly"
    )
    assert all(p["coverage_fraction"] == 0 for p in before["metrics"]["series"])

    backfill_daily_snapshots(db, hh.id, days=60)

    after = analytics.calculate_net_worth_history(
        db, hh.id, start_date=TODAY - timedelta(days=59), end_date=TODAY, interval="daily"
    )
    assert all(p["coverage_fraction"] == 1 for p in after["metrics"]["series"])
    series = {p["date"]: p["net_worth"] for p in after["metrics"]["series"]}
    assert series[TODAY.isoformat()] == 1500.0
    # Sampled by date, not by calendar bucket: before the deposit landed the
    # balance was flat at zero, after it and before the outflow it was 2000.
    assert series[(TODAY - timedelta(days=45)).isoformat()] == 0.0
    assert series[(TODAY - timedelta(days=20)).isoformat()] == 2000.0


# ---- API ----------------------------------------------------------------------


def test_backfill_endpoint_creates_snapshots(client, db):
    owner = register_bootstrap(client)
    client.headers.update(csrf_headers(client, owner))
    hh_id = owner["user"]["household_id"]

    acct = FinancialAccount(
        household_id=hh_id, name="Checking", type="checking", current_balance=300.0
    )
    db.add(acct)
    db.commit()

    resp = client.post("/api/accounts/snapshots/backfill", json={"days": 10})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["accounts"] == 1
    assert body["created"] == 10

    again = client.post("/api/accounts/snapshots/backfill", json={"days": 10})
    assert again.json()["created"] == 0
    assert again.json()["skipped"] == 10


def test_backfill_endpoint_requires_csrf(client, db):
    owner = register_bootstrap(client)
    hh_id = owner["user"]["household_id"]
    db.add(
        FinancialAccount(household_id=hh_id, name="Checking", type="checking", current_balance=1.0)
    )
    db.commit()

    resp = client.post("/api/accounts/snapshots/backfill", json={"days": 3})
    assert resp.status_code == 403


def test_backfill_endpoint_scopes_to_the_callers_household(client, db):
    owner = register_bootstrap(client)
    client.headers.update(csrf_headers(client, owner))

    other = Household(name="Other", currency="USD")
    db.add(other)
    db.flush()
    db.add(
        FinancialAccount(
            household_id=other.id, name="Theirs", type="checking", current_balance=999.0
        )
    )
    db.commit()

    resp = client.post("/api/accounts/snapshots/backfill", json={"days": 3})
    assert resp.status_code == 200
    assert resp.json()["accounts"] == 0
    assert db.query(AccountBalanceSnapshot).count() == 0
