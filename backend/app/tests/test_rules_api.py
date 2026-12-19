"""Categorization rules, merchant management, bulk categorize, splits."""

from datetime import date
from decimal import Decimal

from app.models.transactions import (
    CategorizationRule,
    Category,
    Merchant,
    Transaction,
    TransactionSplit,
)
from app.tests.helpers import csrf_headers, register_bootstrap


def _household_and_account(db, owner, name="Checking"):
    from app.models.accounts import FinancialAccount

    hh_id = owner["user"]["household_id"]
    acct = FinancialAccount(
        household_id=hh_id, name=name, type="checking", current_balance=1000.0
    )
    db.add(acct)
    db.flush()
    return acct


def _category(db, hh_id, name, kind="expense"):
    cat = Category(household_id=hh_id, name=name, kind=kind)
    db.add(cat)
    db.flush()
    return cat


def _txn(db, hh_id, acct, payee, amount=-10.0, *, category=None, source="none", day=None, merchant=None):
    t = Transaction(
        household_id=hh_id,
        account_id=acct.id,
        posted_date=day or date(2026, 3, 1),
        amount=Decimal(str(amount)),
        payee=payee,
        category_id=category.id if category else None,
        category_source=source,
        merchant_id=merchant.id if merchant else None,
    )
    db.add(t)
    db.flush()
    return t


def _setup(client, db):
    owner = register_bootstrap(client)
    headers = csrf_headers(client, owner)
    client.headers.update(headers)
    return owner, _household_and_account(db, owner)


# ---- Rules --------------------------------------------------------------------


def test_create_rule_returns_match_count_and_normalized_pattern(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    _txn(db, hh, acct, "WHOLE FOODS MARKET #123")
    _txn(db, hh, acct, "Shell Oil 9987")
    db.commit()

    resp = client.post(
        "/api/rules",
        json={"description_pattern": "Whole Foods!", "category_id": str(groceries.id)},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["description_pattern"] == "whole foods"  # punctuation/case normalized
    assert body["category_name"] == "Groceries"
    assert body["match_count"] == 1
    assert body["is_active"] is True


def test_create_rule_rejects_duplicates_and_foreign_categories(client, db):
    owner, _acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    from app.models.entities import Household

    foreign = Household(name="Foreign", currency="USD")
    db.add(foreign)
    db.flush()
    other = _category(db, foreign.id, "Other")
    db.commit()
    assert client.post(
        "/api/rules", json={"description_pattern": "whole foods", "category_id": str(groceries.id)}
    ).status_code == 201
    dup = client.post(
        "/api/rules", json={"description_pattern": "Whole Foods", "category_id": str(groceries.id)}
    )
    assert dup.status_code == 409
    bad = client.post(
        "/api/rules", json={"description_pattern": "target", "category_id": str(other.id)}
    )
    assert bad.status_code == 404
    empty = client.post(
        "/api/rules", json={"description_pattern": "***", "category_id": str(groceries.id)}
    )
    assert empty.status_code == 400


def test_rule_endpoints_require_csrf_and_member(client, db):
    owner, _acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    cat = _category(db, hh, "Groceries")
    db.commit()
    saved = dict(client.headers)
    client.headers.pop("X-CSRF-Token", None)
    resp = client.post(
        "/api/rules", json={"description_pattern": "kroger", "category_id": str(cat.id)}
    )
    assert resp.status_code == 403
    client.headers.update(saved)
    assert client.post(
        "/api/rules", json={"description_pattern": "kroger", "category_id": str(cat.id)}
    ).status_code == 201


def test_rule_update_and_delete(client, db):
    owner, _acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    cat = _category(db, hh, "Groceries")
    db.commit()
    rule_id = client.post(
        "/api/rules", json={"description_pattern": "kroger", "category_id": str(cat.id)}
    ).json()["id"]

    patched = client.patch(f"/api/rules/{rule_id}", json={"is_active": False, "priority": 5})
    assert patched.status_code == 200
    assert patched.json()["is_active"] is False
    assert patched.json()["priority"] == 5

    assert client.delete(f"/api/rules/{rule_id}").status_code == 200
    assert client.get("/api/rules").json() == []


def test_rule_preview_reports_what_a_pattern_would_catch(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    _txn(db, hh, acct, "NETFLIX.COM 866-579-7172")
    _txn(db, hh, acct, "Netflix gift card")
    _txn(db, hh, acct, "Spotify")
    db.commit()

    resp = client.get("/api/rules/preview", params={"pattern": "netflix"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["matches"] == 2
    assert {e["payee"] for e in body["examples"]} == {"NETFLIX.COM 866-579-7172", "Netflix gift card"}


def test_rule_preview_handles_rows_without_a_payee(client, db):
    """CSV/connector imports often leave payee null and put the bank text in original_description."""
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    db.add(
        Transaction(
            household_id=hh,
            account_id=acct.id,
            posted_date=date(2026, 3, 1),
            amount=Decimal("-15.99"),
            payee=None,
            original_description="NETFLIX.COM 866-579-7172",
            category_source="none",
        )
    )
    db.commit()

    resp = client.get("/api/rules/preview", params={"pattern": "netflix"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["matches"] == 1
    assert body["examples"][0]["payee"] == "NETFLIX.COM 866-579-7172"


# ---- Applying rules to existing transactions -----------------------------------


def test_apply_rules_dry_run_changes_nothing(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    _txn(db, hh, acct, "Whole Foods Market")
    db.commit()
    client.post("/api/rules", json={"description_pattern": "whole foods", "category_id": str(groceries.id)})

    resp = client.post("/api/rules/apply", json={"dry_run": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["matched"] == 1
    assert body["dry_run"] is True
    assert body["sample"][0]["category"] == "Groceries"
    assert body["sample"][0]["rule"] == "whole foods"

    txn = db.query(Transaction).one()
    db.refresh(txn)
    assert txn.category_id is None
    assert txn.category_source == "none"


def test_apply_rules_writes_categories_but_never_user_choices(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    manual = _category(db, hh, "Household")
    _txn(db, hh, acct, "Whole Foods Market")
    _txn(db, hh, acct, "Whole Foods Bakery", category=manual, source="user")
    _txn(db, hh, acct, "Whole Foods Deli", source="import")
    db.commit()
    client.post("/api/rules", json={"description_pattern": "whole foods", "category_id": str(groceries.id)})

    first = client.post("/api/rules/apply", json={}).json()
    assert first["matched"] == 1  # only the uncategorized one on the first pass
    db.expire_all()
    assert (
        db.query(Transaction).filter(Transaction.category_source == "system").count() == 1
    )
    assert (
        db.query(Transaction)
        .filter(Transaction.category_id == manual.id, Transaction.category_source == "user")
        .count()
        == 1
    )

    # overwrite=true picks up the import guess but still leaves the user choice alone
    second = client.post("/api/rules/apply", json={"overwrite": True}).json()
    assert second["matched"] == 1
    db.expire_all()
    assert db.query(Transaction).filter(Transaction.category_source == "system").count() == 2
    assert (
        db.query(Transaction)
        .filter(Transaction.category_id == manual.id, Transaction.category_source == "user")
        .count()
        == 1
    )

    # nothing left to change on a third pass
    assert client.post("/api/rules/apply", json={"overwrite": True}).json()["matched"] == 0


def test_merchant_default_beats_a_rule_without_rule_filtering(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    dining = _category(db, hh, "Dining")
    merchant = Merchant(household_id=hh, name="Amazon", normalized_name="amazon",
                        default_category_id=dining.id)
    db.add(merchant)
    db.flush()
    _txn(db, hh, acct, "AMAZON MKTPLACE", merchant=merchant)
    db.commit()
    client.post("/api/rules", json={"description_pattern": "amazon", "category_id": str(groceries.id)})

    body = client.post("/api/rules/apply", json={"dry_run": True}).json()
    assert body["matched"] == 1
    assert body["sample"][0]["category"] == "Dining"
    assert body["sample"][0]["rule"] == "merchant default"
    assert body["per_rule"] == {"merchant": 1}


def test_apply_rules_can_be_limited_to_specific_rules(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    fuel = _category(db, hh, "Fuel")
    _txn(db, hh, acct, "Whole Foods Market")
    _txn(db, hh, acct, "Shell Oil")
    db.commit()
    g_rule = client.post("/api/rules", json={"description_pattern": "whole foods", "category_id": str(groceries.id)}).json()
    client.post("/api/rules", json={"description_pattern": "shell", "category_id": str(fuel.id)})

    body = client.post("/api/rules/apply", json={"rule_ids": [g_rule["id"]]}).json()
    assert body["matched"] == 1
    assert body["per_rule"] == {g_rule["id"]: 1}


# ---- Merchants ----------------------------------------------------------------


def test_merchant_crud_and_counts(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    dining = _category(db, hh, "Dining")
    db.commit()

    created = client.post("/api/merchants", json={"name": "Blue Bottle", "default_category_id": str(dining.id)})
    assert created.status_code == 201, created.text
    merchant = created.json()
    assert merchant["category_name"] == "Dining"
    assert merchant["transaction_count"] == 0

    assert client.post("/api/merchants", json={"name": "blue  BOTTLE"}).status_code == 409

    m = db.get(Merchant, merchant["id"])
    _txn(db, hh, acct, "Blue Bottle", merchant=m)
    db.commit()

    listed = client.get("/api/merchants/manage").json()
    assert [x["name"] for x in listed] == ["Blue Bottle"]
    assert listed[0]["transaction_count"] == 1

    renamed = client.patch(f"/api/merchants/{merchant['id']}", json={"name": "Blue Bottle Coffee"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Blue Bottle Coffee"

    blocked = client.delete(f"/api/merchants/{merchant['id']}")
    assert blocked.status_code == 409 and "still reference" in blocked.json()["detail"]


def test_merchant_delete_detaches_rules(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    cat = _category(db, hh, "Groceries")
    merchant = Merchant(household_id=hh, name="Kroger", normalized_name="kroger")
    db.add(merchant)
    db.flush()
    rule = CategorizationRule(
        household_id=hh, description_pattern="kroger", category_id=cat.id, merchant_id=merchant.id
    )
    db.add(rule)
    db.commit()

    merchant_id, rule_id = merchant.id, rule.id
    assert client.delete(f"/api/merchants/{merchant_id}").status_code == 200
    db.expire_all()
    assert db.get(Merchant, merchant_id) is None
    assert db.get(CategorizationRule, rule_id).merchant_id is None


# ---- Bulk categorize + splits --------------------------------------------------


def test_bulk_categorize_sets_and_clears(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    cat = _category(db, hh, "Groceries")
    a = _txn(db, hh, acct, "A")
    b = _txn(db, hh, acct, "B")
    db.commit()

    resp = client.patch(
        "/api/transactions/bulk-category",
        json={"transaction_ids": [str(a.id), str(b.id)], "category_id": str(cat.id)},
    )
    assert resp.status_code == 200
    assert resp.json()["updated"] == 2
    db.expire_all()
    assert db.query(Transaction).filter(Transaction.category_id == cat.id).count() == 2
    assert db.query(Transaction).filter(Transaction.category_source == "user").count() == 2

    cleared = client.patch(
        "/api/transactions/bulk-category",
        json={"transaction_ids": [str(a.id)], "category_id": None},
    )
    assert cleared.status_code == 200
    db.expire_all()
    assert db.get(Transaction, a.id).category_id is None
    assert db.get(Transaction, a.id).category_source == "none"


def test_bulk_categorize_rejects_unknown_transactions(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    cat = _category(db, hh, "Groceries")
    a = _txn(db, hh, acct, "A")
    db.commit()
    resp = client.patch(
        "/api/transactions/bulk-category",
        json={
            "transaction_ids": [str(a.id), "00000000-0000-0000-0000-000000000000"],
            "category_id": str(cat.id),
        },
    )
    assert resp.status_code == 404


def test_splits_round_trip_and_split_count(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    household = _category(db, hh, "Household")
    txn = _txn(db, hh, acct, "Target", amount=-100.0)
    db.commit()

    saved = client.put(
        f"/api/transactions/{txn.id}/splits",
        json=[
            {"category_id": str(groceries.id), "amount": -60.0},
            {"category_id": str(household.id), "amount": -40.0},
        ],
    )
    assert saved.status_code == 200
    assert db.query(TransactionSplit).count() == 2

    listed = client.get("/api/transactions").json()
    assert listed[0]["split_count"] == 2

    bad = client.put(
        f"/api/transactions/{txn.id}/splits",
        json=[{"category_id": str(groceries.id), "amount": -10.0}],
    )
    assert bad.status_code == 400

    assert client.delete(f"/api/transactions/{txn.id}/splits").status_code == 200
    assert db.query(TransactionSplit).count() == 0
    assert client.get("/api/transactions").json()[0]["split_count"] == 0


def test_uncategorized_filter(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    cat = _category(db, hh, "Groceries")
    _txn(db, hh, acct, "Categorized", category=cat, source="user")
    _txn(db, hh, acct, "Loose")
    db.commit()
    rows = client.get("/api/transactions", params={"uncategorized_only": True}).json()
    assert [r["payee"] for r in rows] == ["Loose"]


def test_merchant_detail_endpoint(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    cat = _category(db, hh, "Groceries")
    merchant = Merchant(
        household_id=hh, name="Kroger", normalized_name="kroger", default_category_id=cat.id
    )
    db.add(merchant)
    db.flush()
    _txn(db, hh, acct, "KROGER", merchant=merchant)
    db.commit()

    body = client.get(f"/api/merchants/{merchant.id}").json()
    assert body["name"] == "Kroger"
    assert body["category_name"] == "Groceries"
    assert body["transaction_count"] == 1


def test_merchant_detail_describes_the_statement_window(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    brokerage = _household_and_account(db, owner, name="Brokerage")
    groceries = _category(db, hh, "Groceries")
    merchant = Merchant(household_id=hh, name="Safeway", normalized_name="safeway")
    db.add(merchant)
    db.flush()

    inside = _txn(db, hh, acct, "SAFEWAY #123", -40.0, day=date(2026, 3, 5), merchant=merchant)
    inside.original_description = "SAFEWAY STORE 123 03/05 CARD 9876"
    _txn(db, hh, brokerage, "WEB PAYMENT", -5.0, day=date(2026, 3, 9), merchant=merchant)
    _txn(db, hh, acct, "SAFEWAY #123", -60.0, day=date(2026, 1, 2), merchant=merchant, category=groceries)
    _txn(db, hh, acct, "SAFEWAY #123", -70.0, day=date(2026, 5, 2), merchant=merchant)
    db.commit()

    body = client.get(
        f"/api/merchants/{merchant.id}",
        params={"start_date": "2026-03-01", "end_date": "2026-03-31"},
    ).json()

    assert body["transaction_count"] == 4  # all time, from the management row
    assert body["period_transactions"] == 2
    assert body["period_total"] == 45.0
    assert body["uncategorized_transactions"] == 2
    assert body["first_seen"] == "2026-01-02"
    assert body["last_seen"] == "2026-05-02"
    assert {account["name"] for account in body["accounts"]} == {"Checking", "Brokerage"}
    checking = next(a for a in body["accounts"] if a["name"] == "Checking")
    assert checking["transaction_count"] == 1 and checking["total"] == 40.0
    descriptors = [d["text"] for d in body["descriptors"]]
    assert "SAFEWAY STORE 123 03/05 CARD 9876" in descriptors
    assert "WEB PAYMENT" in descriptors


def test_categorize_merchant_sets_default_without_touching_history(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    merchant = Merchant(household_id=hh, name="Amazon", normalized_name="amazon")
    db.add(merchant)
    db.flush()
    txn = _txn(db, hh, acct, "AMAZON", merchant=merchant)
    db.commit()

    resp = client.post(
        f"/api/merchants/{merchant.id}/categorize",
        json={"category_id": str(groceries.id)},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["merchant"]["category_name"] == "Groceries"
    assert body["updated_transactions"] == 0
    db.expire_all()
    assert db.get(Merchant, merchant.id).default_category_id == groceries.id
    assert db.get(Transaction, txn.id).category_id is None
    assert db.get(Transaction, txn.id).category_source == "none"


def test_categorize_merchant_applies_to_period_and_skips_allocated_rows(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    dining = _category(db, hh, "Dining")
    groceries = _category(db, hh, "Groceries")
    merchant = Merchant(
        household_id=hh, name="Amazon", normalized_name="amazon", default_category_id=dining.id
    )
    db.add(merchant)
    db.flush()
    in_period = _txn(
        db, hh, acct, "AMAZON 1", merchant=merchant, category=dining, source="merchant",
        day=date(2026, 3, 5),
    )
    outside = _txn(
        db, hh, acct, "AMAZON 2", merchant=merchant, category=dining, source="merchant",
        day=date(2026, 4, 5),
    )
    split_txn = _txn(
        db, hh, acct, "AMAZON 3", merchant=merchant, category=dining, source="merchant",
        day=date(2026, 3, 6),
    )
    transfer = _txn(
        db, hh, acct, "AMAZON 4", merchant=merchant, category=dining, source="merchant",
        day=date(2026, 3, 7),
    )
    transfer.is_transfer = True
    db.add(TransactionSplit(transaction_id=split_txn.id, category_id=dining.id, amount=-10.0))
    db.commit()

    resp = client.post(
        f"/api/merchants/{merchant.id}/categorize",
        json={
            "category_id": str(groceries.id),
            "apply_existing": True,
            "start_date": "2026-03-01",
            "end_date": "2026-03-31",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["updated_transactions"] == 1
    assert body["skipped_transactions"] == 2
    db.expire_all()
    fixed = db.get(Transaction, in_period.id)
    assert fixed.category_id == groceries.id
    assert fixed.category_source == "user"
    assert db.get(Transaction, outside.id).category_id == dining.id
    assert db.get(Transaction, split_txn.id).category_id == dining.id
    assert db.get(Transaction, transfer.id).category_id == dining.id
    assert db.get(Merchant, merchant.id).default_category_id == groceries.id


def test_categorize_merchant_can_clear_default_and_history(client, db):
    owner, acct = _setup(client, db)
    hh = owner["user"]["household_id"]
    groceries = _category(db, hh, "Groceries")
    merchant = Merchant(
        household_id=hh, name="Target", normalized_name="target",
        default_category_id=groceries.id,
    )
    db.add(merchant)
    db.flush()
    txn = _txn(db, hh, acct, "TARGET", merchant=merchant, category=groceries, source="user")
    db.commit()

    body = client.post(
        f"/api/merchants/{merchant.id}/categorize",
        json={"category_id": None, "apply_existing": True},
    ).json()
    assert body["merchant"]["default_category_id"] is None
    assert body["updated_transactions"] == 1
    db.expire_all()
    cleared = db.get(Transaction, txn.id)
    assert cleared.category_id is None
    assert cleared.category_source == "none"
