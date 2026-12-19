"""The categorizer wizard's queue endpoint and its bulk save."""

import uuid
from datetime import date
from decimal import Decimal

from app.models.accounts import FinancialAccount
from app.models.entities import Household
from app.models.transactions import (
    CategorizationRule,
    Category,
    Merchant,
    Transaction,
    TransactionSplit,
)
from app.tests.helpers import csrf_headers, register_bootstrap


def _household(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    account = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(account)
    db.commit()
    return household_id, account


def _txn(db, household_id, account, day, amount, *, payee, merchant=None, transfer=False):
    txn = Transaction(
        household_id=household_id,
        account_id=account.id,
        posted_date=day,
        amount=Decimal(str(amount)),
        payee=payee,
        original_description=payee,
        merchant_id=merchant.id if merchant else None,
        is_transfer=transfer,
        status="posted",
    )
    db.add(txn)
    db.commit()
    return txn


def _merchant(db, household_id, name, default=None):
    merchant = Merchant(
        household_id=household_id,
        name=name,
        normalized_name=name.lower(),
        default_category_id=default.id if default else None,
    )
    db.add(merchant)
    db.commit()
    return merchant


def test_uncategorized_groups_rank_merchants_and_keep_samples(client, db):
    household_id, account = _household(client, db)
    corner = _merchant(db, household_id, "Corner Store")
    _txn(
        db, household_id, account, date(2026, 1, 4), -120.00, payee="CORNER STORE", merchant=corner
    )
    _txn(db, household_id, account, date(2026, 1, 9), -30.00, payee="CORNER STORE", merchant=corner)
    _txn(db, household_id, account, date(2026, 1, 5), -15.00, payee="CITY PARKING")
    _txn(db, household_id, account, date(2026, 1, 6), -999.00, payee="TRANSFER OUT", transfer=True)

    resp = client.get(
        "/api/analytics/spending/categorizer-queue",
        params={"start": "2026-01-01", "end": "2026-01-31"},
    )
    assert resp.status_code == 200, resp.text
    metrics = resp.json()["metrics"]
    assert metrics["total"] == 165.0
    assert metrics["transaction_count"] == 3
    assert metrics["merchant_count"] == 2
    names = [group["name"] for group in metrics["groups"]]
    assert names == ["Corner Store", "CITY PARKING"]
    top = metrics["groups"][0]
    assert top["total"] == 150.0
    assert top["transaction_count"] == 2
    assert top["first_date"] == "2026-01-04"
    assert top["last_date"] == "2026-01-09"
    assert top["samples"] == ["CORNER STORE"]
    assert top["suggested_category_id"] is None
    assert metrics["groups"][1]["merchant_id"] is None
    assert metrics["groups"][1]["name"] == "CITY PARKING"


def test_uncategorized_groups_suggest_existing_rules_and_defaults(client, db):
    household_id, account = _household(client, db)
    groceries = Category(household_id=household_id, name="Groceries", kind="expense")
    dining = Category(household_id=household_id, name="Dining Out", kind="expense")
    db.add_all([groceries, dining])
    db.commit()
    corner = _merchant(db, household_id, "Corner Store", default=groceries)
    db.add(
        CategorizationRule(
            household_id=household_id,
            description_pattern="parking",
            category_id=dining.id,
            priority=10,
            is_active=True,
        )
    )
    db.commit()
    _txn(
        db, household_id, account, date(2026, 1, 4), -120.00, payee="CORNER STORE", merchant=corner
    )
    _txn(db, household_id, account, date(2026, 1, 5), -15.00, payee="CITY PARKING")

    metrics = client.get(
        "/api/analytics/spending/categorizer-queue",
        params={"start": "2026-01-01", "end": "2026-01-31"},
    ).json()["metrics"]
    assert metrics["category_name"] == "Uncategorized"

    by_name = {group["name"]: group for group in metrics["groups"]}
    assert by_name["Corner Store"]["suggested_category_name"] == "Groceries"
    assert by_name["Corner Store"]["suggested_source"] == "merchant"
    assert by_name["CITY PARKING"]["suggested_category_name"] == "Dining Out"
    assert by_name["CITY PARKING"]["suggested_source"] == "rule"


def test_uncategorized_groups_leave_categorized_rows_out(client, db):
    household_id, account = _household(client, db)
    groceries = Category(household_id=household_id, name="Groceries", kind="expense")
    db.add(groceries)
    db.commit()
    done = _txn(db, household_id, account, date(2026, 1, 4), -50.00, payee="SAFEWAY")
    done.category_id = groceries.id
    done.category_source = "user"
    db.commit()
    _txn(db, household_id, account, date(2026, 1, 5), -15.00, payee="CITY PARKING")

    metrics = client.get(
        "/api/analytics/spending/categorizer-queue",
        params={"start": "2026-01-01", "end": "2026-01-31"},
    ).json()["metrics"]
    assert metrics["category_name"] == "Uncategorized"
    assert [group["name"] for group in metrics["groups"]] == ["CITY PARKING"]
    assert metrics["total"] == 15.0


def test_bulk_categorize_sets_defaults_and_repairs_the_window(client, db):
    household_id, account = _household(client, db)
    groceries = Category(household_id=household_id, name="Groceries", kind="expense")
    db.add(groceries)
    db.commit()
    market = _merchant(db, household_id, "Green Market")
    inside = _txn(
        db, household_id, account, date(2026, 1, 10), -40.00, payee="GREEN MARKET", merchant=market
    )
    outside = _txn(
        db, household_id, account, date(2025, 12, 10), -20.00, payee="GREEN MARKET", merchant=market
    )
    _txn(db, household_id, account, date(2026, 1, 11), -5.00, payee="CITY PARKING")

    resp = client.post(
        "/api/merchants/bulk-categorize",
        json={
            "assignments": [
                {"merchant_id": str(market.id), "category_id": str(groceries.id)},
                {"payee": "CITY PARKING", "category_id": str(groceries.id)},
            ],
            "apply_existing": True,
            "start_date": "2026-01-01",
            "end_date": "2026-01-31",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["merchants_updated"] == 1
    assert body["updated_transactions"] == 2
    assert [result["updated_transactions"] for result in body["results"]] == [1, 1]

    db.expire_all()
    assert db.get(Transaction, inside.id).category_id == groceries.id
    assert db.get(Transaction, inside.id).category_source == "user"
    assert db.get(Transaction, outside.id).category_id is None
    assert db.get(Merchant, market.id).default_category_id == groceries.id
    parking = db.query(Transaction).filter(Transaction.payee == "CITY PARKING").one()
    assert parking.category_id == groceries.id


def test_bulk_categorize_leaves_transfers_and_splits_alone(client, db):
    household_id, account = _household(client, db)
    groceries = Category(household_id=household_id, name="Groceries", kind="expense")
    db.add(groceries)
    db.commit()
    market = _merchant(db, household_id, "Green Market")
    split_txn = _txn(
        db, household_id, account, date(2026, 1, 8), -60.00, payee="GREEN MARKET", merchant=market
    )
    db.add(TransactionSplit(transaction_id=split_txn.id, amount=Decimal("-60.00")))
    _txn(db, household_id, account, date(2026, 1, 9), -25.00, payee="GREEN MARKET", merchant=market)

    resp = client.post(
        "/api/merchants/bulk-categorize",
        json={"assignments": [{"merchant_id": str(market.id), "category_id": str(groceries.id)}]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["updated_transactions"] == 1
    assert resp.json()["skipped_transactions"] == 1
    db.expire_all()
    assert db.get(Transaction, split_txn.id).category_id is None


def test_bulk_categorize_rejects_a_foreign_merchant(client, db):
    household_id, account = _household(client, db)
    groceries = Category(household_id=household_id, name="Groceries", kind="expense")
    db.add(groceries)
    db.commit()
    theirs = Household(name="Another household")
    db.add(theirs)
    db.commit()
    other = Merchant(household_id=theirs.id, name="Theirs", normalized_name="theirs")
    db.add(other)
    db.commit()

    resp = client.post(
        "/api/merchants/bulk-categorize",
        json={"assignments": [{"merchant_id": str(other.id), "category_id": str(groceries.id)}]},
    )
    assert resp.status_code == 404


def test_bulk_categorize_requires_a_target(client, db):
    _household(client, db)
    resp = client.post(
        "/api/merchants/bulk-categorize",
        json={"assignments": [{"category_id": None}]},
    )
    assert resp.status_code == 422


def test_categorizer_queue_can_target_one_category(client, db):
    household_id, account = _household(client, db)
    groceries = Category(household_id=household_id, name="Groceries", kind="expense")
    db.add(groceries)
    db.commit()
    market = _merchant(db, household_id, "Green Market")
    filed = _txn(
        db, household_id, account, date(2026, 1, 4), -80.00, payee="GREEN MARKET", merchant=market
    )
    filed.category_id = groceries.id
    db.commit()
    _txn(db, household_id, account, date(2026, 1, 5), -15.00, payee="CITY PARKING")

    metrics = client.get(
        "/api/analytics/spending/categorizer-queue",
        params={"start": "2026-01-01", "end": "2026-01-31", "category_name": "Groceries"},
    ).json()["metrics"]
    assert metrics["category_name"] == "Groceries"
    assert metrics["total"] == 80.0
    assert [group["name"] for group in metrics["groups"]] == ["Green Market"]
