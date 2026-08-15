"""SimpleFIN connector: provider parsing, sync pipeline, balance sign
normalization, encryption, API authorization, and the sync job."""

import base64
import uuid
from datetime import date
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.imports.providers import PROVIDER_REGISTRY
from app.imports.simplefin_provider import SimpleFinError, SimpleFinProvider
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import Household, User
from app.models.imports import ImportBatch
from app.models.transactions import Transaction
from app.security.encryption import decrypt_json, encrypt_json
from app.services.sync import normalize_balance, sync_institution
from app.tests.helpers import csrf_headers, register_bootstrap

SAMPLE_PAYLOAD = {
    "errors": [],
    "accounts": [
        {
            "org": {"domain": "examplebank.com", "sfin-url": "https://examplebank.com/simplefin"},
            "id": "Acct-1001",
            "name": "Everyday Checking",
            "currency": "USD",
            "balance": "2450.12",
            "available-balance": "2300.00",
            "balance-date": 1755222000,
            "transactions": [
                {
                    "id": "tx-1",
                    "posted": 1755180000,
                    "transacted_at": 1755180000,
                    "amount": "-87.43",
                    "description": "SAFEWAY GROCERY",
                    "payee": "Safeway",
                    "memo": "",
                    "pending": False,
                },
                {
                    "id": "tx-2",
                    "posted": 1755093600,
                    "transacted_at": 1755093600,
                    "amount": "2600.00",
                    "description": "PAYROLL DEPOSIT",
                    "payee": "Acme Corp",
                    "memo": "",
                    "pending": False,
                },
            ],
        },
        {
            "org": {"domain": "examplebank.com", "sfin-url": "https://examplebank.com/simplefin"},
            "id": "Acct-2002",
            "name": "Rewards Card",
            "currency": "USD",
            "balance": "920.55",
            "available-balance": None,
            "balance-date": 1755222000,
            "transactions": [{
                "id": "tx-3",
                "posted": 1755220000,
                "transacted_at": None,
                "amount": "-15.49",
                "description": "NETFLIX",
                "payee": None,
                "memo": "",
                "pending": True,
            }],
        },
    ],
}


def _transport_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=SAMPLE_PAYLOAD, request=request)


def make_simplefin_client():
    return httpx.Client(transport=httpx.MockTransport(_transport_handler))


# ---- Provider ---------------------------------------------------------------


def test_provider_parses_accounts_transactions_balances(db):
    from app.security.encryption import encrypt_json

    hh = Household(name="T")
    db.add(hh)
    db.flush()
    inst = Institution(
        household_id=hh.id, name="Example Bank", connector_type="simplefin",
        connector_config_encrypted=encrypt_json({"setup_token": "demo-setup-token"}),
    )
    db.add(inst)
    db.commit()

    provider = SimpleFinProvider(transport=httpx.MockTransport(_transport_handler))
    result = provider.fetch(inst)
    assert result.errors == []
    assert len(result.source_accounts) == 2

    checking = result.source_accounts[0]
    assert checking.source_id == "Acct-1001"
    assert checking.balance == Decimal("2450.12")
    assert checking.available_balance == Decimal("2300.00")
    assert len(checking.raw_transactions) == 2
    t1 = checking.raw_transactions[0]
    assert t1.external_id == "tx-1"
    assert t1.amount == Decimal("-87.43")
    assert t1.payee == "Safeway"
    assert t1.is_pending is False
    assert t1.source_account_id == "Acct-1001"
    assert t1.posted_date is not None

    card = result.source_accounts[1]
    assert card.raw_transactions[0].is_pending is True
    assert card.raw_transactions[0].amount == Decimal("-15.49")


def test_provider_sends_basic_auth_and_missing_credentials_fail(db):
    hh = Household(name="T")
    db.add(hh)
    db.flush()
    inst = Institution(
        household_id=hh.id, name="Example Bank", connector_type="simplefin",
        connector_config_encrypted=encrypt_json({"setup_token": "setup-token-abc"}),
    )
    db.add(inst)
    db.commit()

    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization", "")
        seen["path"] = request.url.path
        return httpx.Response(200, json=SAMPLE_PAYLOAD, request=request)

    provider = SimpleFinProvider(transport=httpx.MockTransport(handler))
    provider.fetch(inst)
    expected = "Basic " + base64.b64encode(b"setup-token-abc:").decode()
    assert seen["auth"] == expected
    assert seen["path"].endswith("/simplefin")

    # No credentials configured -> clear error, never plaintext fallback.
    inst.connector_config_encrypted = None
    db.commit()
    with pytest.raises(SimpleFinError, match="No SimpleFIN credentials"):
        provider.fetch(inst)


def test_provider_protocol_wrappers(db):
    hh = Household(name="T")
    db.add(hh)
    db.flush()
    inst = Institution(
        household_id=hh.id, name="Example Bank", connector_type="simplefin",
        connector_config_encrypted=encrypt_json({"setup_token": "t"}),
    )
    db.add(inst)
    db.commit()
    provider = SimpleFinProvider(transport=httpx.MockTransport(_transport_handler))
    txns = provider.fetch_transactions(inst, since=date(2020, 1, 1))
    assert len(txns) == 3
    balances = provider.fetch_balances(inst)
    assert len(balances) == 2
    assert balances[0].balance == Decimal("2450.12")


# ---- Sync service ------------------------------------------------------------

class FakeSimpleFin:
    """In-memory provider double for sync tests (no HTTP)."""

    name = "simplefin"

    def __init__(self, accounts: list):
        self.accounts = accounts

    def fetch(self, institution):
        from app.imports.simplefin_provider import SimpleFinFetchResult

        return SimpleFinFetchResult(source_accounts=self.accounts, errors=[])


def _source_account(source_id, name, balance="100.00", balance_date=date(2026, 8, 10), txns=()):
    from app.imports.csv_import import RawTransaction
    from app.imports.simplefin_provider import SimpleFinSourceAccount

    return SimpleFinSourceAccount(
        source_id=source_id,
        name=name,
        currency="USD",
        balance=Decimal(balance),
        available_balance=None,
        balance_date=balance_date,
        raw_transactions=[
            RawTransaction(
                external_id=t["id"], posted_date=t["date"], amount=Decimal(t["amount"]),
                payee=t.get("payee"), description=t.get("description"),
                source_account_id=source_id,
            )
            for t in txns
        ],
    )


def _sync_fixture(db):
    hh = Household(name="T")
    db.add(hh)
    db.flush()
    user = User(household_id=hh.id, email="owner@example.com", display_name="O",
                password_hash="x", role="owner")
    db.add(user)
    inst = Institution(household_id=hh.id, name="Example Bank", connector_type="simplefin",
                       connector_config_encrypted=encrypt_json({"setup_token": "t"}))
    db.add(inst)
    db.flush()
    checking = FinancialAccount(household_id=hh.id, institution_id=inst.id, name="Checking",
                                type="checking", source_account_id="Acct-1001")
    credit = FinancialAccount(household_id=hh.id, institution_id=inst.id, name="Card",
                              type="credit_card", source_account_id="Acct-2002")
    db.add_all([checking, credit])
    db.commit()
    return hh, user, inst, checking, credit


def test_sync_imports_transactions_and_balances_idempotently(db):
    hh, user, inst, checking, _credit = _sync_fixture(db)
    txns = [
        {"id": "tx-1", "date": date(2026, 8, 8), "amount": "-87.43", "payee": "Safeway"},
        {"id": "tx-2", "date": date(2026, 8, 9), "amount": "2600.00", "payee": "Acme Corp"},
    ]
    provider = FakeSimpleFin([
        _source_account("Acct-1001", "Checking", "2450.12", date(2026, 8, 10), txns),
    ])

    summary = sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)
    assert summary["accounts_synced"] == 1
    assert summary["transactions_imported"] == 2
    assert summary["balances_updated"] == 1

    rows = db.scalars(select(Transaction).where(Transaction.account_id == checking.id)).all()
    assert {t.source_transaction_id for t in rows} == {"tx-1", "tx-2"}
    assert any(t.payee == "Safeway" and float(t.amount) == -87.43 for t in rows)

    snap = db.scalar(select(AccountBalanceSnapshot).where(
        AccountBalanceSnapshot.account_id == checking.id
    ))
    assert float(snap.balance) == 2450.12
    assert float(checking.current_balance) == 2450.12
    assert snap.source == "simplefin"

    # Second sync: everything is a duplicate, snapshot upserted in place.
    summary2 = sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)
    assert summary2["transactions_imported"] == 0
    assert summary2["transactions_duplicate"] == 2
    assert db.scalar(select(Transaction).where(Transaction.account_id == checking.id).limit(2)).id is not None
    assert len(db.scalars(select(Transaction).where(Transaction.account_id == checking.id)).all()) == 2
    assert len(db.scalars(select(AccountBalanceSnapshot).where(
        AccountBalanceSnapshot.account_id == checking.id
    )).all()) == 1


def test_sync_normalizes_liability_sign_and_reports_unmatched(db):
    hh, user, inst, checking, credit = _sync_fixture(db)
    provider = FakeSimpleFin([
        _source_account("Acct-2002", "Card", "920.55", date(2026, 8, 10),
                        [{"id": "tx-3", "date": date(2026, 8, 9), "amount": "-15.49", "payee": None}]),
        _source_account("Acct-9999", "Unlinked Brokerage", "5000.00", date(2026, 8, 10), []),
    ])

    summary = sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)
    # Credit card balance arrives positive-owed; stored negative.
    assert float(credit.current_balance) == -920.55
    # Unlinked source account is reported, not silently dropped.
    assert [u["source_id"] for u in summary["unmatched_source_accounts"]] == ["Acct-9999"]
    assert summary["transactions_imported"] == 1


def test_normalize_balance_rules(db):
    hh = Household(name="T")
    db.add(hh)
    db.flush()
    checking = FinancialAccount(household_id=hh.id, name="C", type="checking")
    credit = FinancialAccount(household_id=hh.id, name="CC", type="credit_card")
    db.add_all([checking, credit])
    db.commit()
    assert normalize_balance(checking, 100.0) == 100.0
    assert normalize_balance(checking, -5.0) == -5.0
    assert normalize_balance(credit, 920.0) == -920.0  # owed, reported positive
    assert normalize_balance(credit, -20.0) == -20.0  # credit balance, kept


# ---- API ----------------------------------------------------------------------

def test_connector_api_flow(client, db, monkeypatch):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])

    inst = Institution(household_id=household_id, name="Example Bank", connector_type="csv")
    db.add(inst)
    db.flush()
    acct = FinancialAccount(household_id=household_id, institution_id=inst.id, name="Checking",
                            type="checking", source_account_id="Acct-1001")
    db.add(acct)
    db.commit()

    # Configure: encrypts the token, never returns it.
    resp = client.put(f"/api/institutions/{inst.id}/connector-config",
                      json={"setup_token": "my-simplefin-setup-token"})
    assert resp.status_code == 200
    db.expire_all()
    stored = db.get(Institution, inst.id)
    assert decrypt_json(stored.connector_config_encrypted)["setup_token"] == "my-simplefin-setup-token"

    status = client.get(f"/api/institutions/{inst.id}/connector-status").json()
    assert status["configured"] is True
    assert status["connector"] == "simplefin"
    assert "setup_token" not in str(status)

    # Manual sync through a fake provider.
    fake = FakeSimpleFin([
        _source_account("Acct-1001", "Checking", "2450.12", date(2026, 8, 10),
                        [{"id": "tx-1", "date": date(2026, 8, 8), "amount": "-87.43", "payee": "Safeway"}]),
    ])
    monkeypatch.setitem(PROVIDER_REGISTRY, "simplefin", fake)
    resp = client.post(f"/api/institutions/{inst.id}/sync")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["transactions_imported"] == 1
    assert body["accounts_synced"] == 1

    # Status now shows the last sync batch.
    status2 = client.get(f"/api/institutions/{inst.id}/connector-status").json()
    assert status2["last_sync"]["rows_imported"] == 1

    # Clearing removes credentials and resets the connector type.
    assert client.delete(f"/api/institutions/{inst.id}/connector-config").status_code == 200
    db.expire_all()
    assert db.get(Institution, inst.id).connector_config_encrypted is None


def test_connector_api_authz_and_csrf(client, db):
    data = register_bootstrap(client)
    household_id = uuid.UUID(data["user"]["household_id"])
    inst = Institution(household_id=household_id, name="Bank", connector_type="csv")
    db.add(inst)
    db.commit()

    # CSRF required: no X-CSRF-Token header -> 403.
    resp = client.put(f"/api/institutions/{inst.id}/connector-config",
                      json={"setup_token": "whatever-token"})
    assert resp.status_code == 403

    # Viewer cannot configure or sync.
    client.headers.update(csrf_headers(client, data))
    client.post("/api/auth/register", json={
        "email": "viewer2@example.com", "password": "correct-horse-battery",
        "display_name": "V", "role": "viewer",
    })
    from app.tests.helpers import login

    client.post("/api/auth/logout")
    viewer = login(client, "viewer2@example.com", "correct-horse-battery")
    client.headers.update(csrf_headers(client, viewer))
    assert client.put(f"/api/institutions/{inst.id}/connector-config",
                      json={"setup_token": "whatever-token"}).status_code == 403
    assert client.post(f"/api/institutions/{inst.id}/sync").status_code == 403
    # Viewer can read status.
    assert client.get(f"/api/institutions/{inst.id}/connector-status").status_code == 200


def test_connector_config_refused_without_encryption_key(client, db, monkeypatch):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    inst = Institution(household_id=household_id, name="Bank", connector_type="csv")
    db.add(inst)
    db.commit()

    from app.config import settings as s

    monkeypatch.setattr(s, "encryption_key", "")
    resp = client.put(f"/api/institutions/{inst.id}/connector-config",
                      json={"setup_token": "whatever-token"})
    assert resp.status_code == 400
    assert "ENCRYPTION_KEY" in resp.json()["detail"]


def test_sync_connectors_job_iterates_configured_institutions(db, monkeypatch):
    hh, user, inst, checking, _credit = _sync_fixture(db)
    fake = FakeSimpleFin([
        _source_account("Acct-1001", "Checking", "99.00", date(2026, 8, 10),
                        [{"id": "tx-9", "date": date(2026, 8, 8), "amount": "-5.00", "payee": "Coffee"}]),
    ])
    monkeypatch.setitem(PROVIDER_REGISTRY, "simplefin", fake)

    from app.jobs.tasks import sync_connectors_job

    sync_connectors_job()

    from app.database import SessionLocal

    session = SessionLocal()
    try:
        rows = session.scalars(select(Transaction).where(Transaction.household_id == hh.id)).all()
        assert len(rows) == 1
        assert rows[0].source_transaction_id == "tx-9"
        batches = session.scalars(select(ImportBatch).where(ImportBatch.household_id == hh.id)).all()
        assert any(b.source_type == "simplefin" for b in batches)
    finally:
        session.close()
