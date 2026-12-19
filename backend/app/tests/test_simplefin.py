"""SimpleFIN connector: provider parsing, sync pipeline, balance sign
normalization, encryption, API authorization, and the sync job."""

import base64
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select, update

from app.config import settings
from app.imports.providers import PROVIDER_REGISTRY
from app.imports.simplefin_provider import (
    SimpleFinError,
    SimpleFinProvider,
    claim_setup_token,
    decode_setup_token,
    split_access_url,
)
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import Household, User
from app.models.imports import ImportBatch
from app.models.transactions import Transaction
from app.security.encryption import decrypt_json, encrypt_json
from app.services.sync import (
    HISTORY_START_KEY,
    connector_config,
    history_backfilled_through,
    normalize_balance,
    sync_institution,
)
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
    assert seen["path"].endswith("/simplefin/accounts")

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
    txns = provider.fetch_transactions(inst, since=date(2025, 8, 1))
    assert len(txns) == 3
    balances = provider.fetch_balances(inst)
    assert len(balances) == 2
    assert balances[0].balance == Decimal("2450.12")


def test_provider_always_sends_an_explicit_date_window(db):
    """The bridge returns only today's transactions when no window is sent."""
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return _transport_handler(request)

    SimpleFinProvider(transport=httpx.MockTransport(handler)).fetch(
        _institution_with_config(db, {"access_url": ACCESS_URL})
    )

    expected_windows = -(-(settings.simplefin_lookback_days + 1) // 45)
    assert len(seen) == expected_windows
    for params in seen:
        span = int(params["end-date"]) - int(params["start-date"])
        assert 0 < span <= 45 * 86400
    for earlier, later in zip(seen, seen[1:], strict=False):
        # Consecutive windows: the next starts one second after the last ended.
        assert int(later["start-date"]) - int(earlier["end-date"]) == 1
    last_end = datetime.fromtimestamp(int(seen[-1]["end-date"]), tz=UTC).date()
    assert last_end == datetime.now(UTC).date()


def test_provider_splits_a_long_window_and_merges_transactions(db):
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        start = int(params["start-date"])
        calls.append(start)
        payload = {
            "errors": [],
            "accounts": [{
                "id": "Acct-1001", "name": "Checking", "currency": "USD",
                "balance": "2450.12", "balance-date": 1755222000,
                "transactions": [{
                    "id": f"tx-{start}", "posted": start + 3600,
                    "amount": "-10.00", "description": "TEST",
                }],
            }],
        }
        return httpx.Response(200, json=payload, request=request)

    provider = SimpleFinProvider(transport=httpx.MockTransport(handler))
    result = provider.fetch(
        _institution_with_config(db, {"access_url": ACCESS_URL}),
        start_date=date(2026, 1, 1),
        end_date=date(2026, 3, 1),
    )

    assert len(calls) == 2  # 60 days -> 45 + 15
    assert len(result.source_accounts) == 1
    assert len(result.source_accounts[0].raw_transactions) == 2


def test_provider_deduplicates_a_transaction_seen_in_two_windows(db):
    provider = SimpleFinProvider(transport=httpx.MockTransport(_transport_handler))
    result = provider.fetch(
        _institution_with_config(db, {"access_url": ACCESS_URL}),
        start_date=date(2026, 1, 1),
        end_date=date(2026, 3, 1),
    )
    by_id = {acct.source_id: acct for acct in result.source_accounts}
    assert [t.external_id for t in by_id["Acct-1001"].raw_transactions] == ["tx-1", "tx-2"]
    assert [t.external_id for t in by_id["Acct-2002"].raw_transactions] == ["tx-3"]


# ---- Sync service ------------------------------------------------------------

class FakeSimpleFin:
    """In-memory provider double for sync tests (no HTTP)."""

    name = "simplefin"

    def __init__(self, accounts: list):
        self.accounts = accounts
        self.windows: list[date | None] = []

    def fetch(self, institution):
        from app.imports.simplefin_provider import SimpleFinFetchResult

        return SimpleFinFetchResult(source_accounts=self.accounts, errors=[])

    def fetch_windowed(self, institution, *, start_date=None, end_date=None):
        self.windows.append(start_date)
        return self.fetch(institution)


def _source_account(
    source_id, name, balance="100.00", balance_date=date(2026, 8, 10), txns=(),
    org_name=None, org_domain=None, org_url=None,
):
    from app.imports.csv_import import RawTransaction
    from app.imports.simplefin_provider import SimpleFinSourceAccount

    return SimpleFinSourceAccount(
        source_id=source_id,
        name=name,
        currency="USD",
        balance=Decimal(balance),
        available_balance=None,
        balance_date=balance_date,
        org_name=org_name,
        org_domain=org_domain,
        org_url=org_url,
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


def test_sync_widens_the_window_to_cover_a_gap(db):
    """A gap (app down, connector added later) must not silently drop history."""
    hh, user, inst, checking, _credit = _sync_fixture(db)
    txns = [{"id": "tx-1", "date": date(2026, 8, 8), "amount": "-87.43", "payee": "Safeway"}]
    first = FakeSimpleFin([
        _source_account("Acct-1001", "Checking", "2450.12", date(2026, 8, 10), txns),
    ])
    sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=first)
    # First sync: the whole configured lookback, not just today.
    assert first.windows == [
        datetime.now(UTC).date() - timedelta(days=settings.simplefin_lookback_days)
    ]
    # And the backfill is on record so later syncs can be incremental.
    assert history_backfilled_through(inst) == first.windows[0]

    # Pretend the last successful sync happened 40 days ago.
    db.execute(
        update(ImportBatch)
        .where(ImportBatch.institution_id == inst.id)
        .values(created_at=datetime.now(UTC) - timedelta(days=40))
    )
    db.commit()

    after_gap = FakeSimpleFin([
        _source_account("Acct-1001", "Checking", "2450.12", date(2026, 8, 10), txns),
    ])
    sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=after_gap)
    assert after_gap.windows[0] is not None
    assert (datetime.now(UTC).date() - after_gap.windows[0]).days >= 40
    # The next sync only needs the overlap around the previous run.
    steady = FakeSimpleFin([
        _source_account("Acct-1001", "Checking", "2450.12", date(2026, 8, 10), txns),
    ])
    sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=steady)
    assert steady.windows[0] is not None
    assert (datetime.now(UTC).date() - steady.windows[0]).days <= 4


def test_sync_backfills_a_connection_that_already_had_batches(db):
    """Logged bug: batches existed from the date-less code, so sync read 3 days."""
    hh, user, inst, checking, _credit = _sync_fixture(db)
    txns = [{"id": "tx-1", "date": date(2026, 8, 8), "amount": "-87.43", "payee": "Safeway"}]
    account = _source_account("Acct-1001", "Checking", "2450.12", date(2026, 8, 10), txns)
    sync_institution(
        db, household_id=hh.id, user=user, institution=inst, provider=FakeSimpleFin([account])
    )

    # Simulate a pre-fix install: batches on file, no record of a backfill.
    config = connector_config(inst)
    config.pop(HISTORY_START_KEY)
    inst.connector_config_encrypted = encrypt_json(config)
    db.commit()

    upgraded = FakeSimpleFin([account])
    sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=upgraded)
    assert upgraded.windows[0] == (
        datetime.now(UTC).date() - timedelta(days=settings.simplefin_lookback_days)
    )


def test_sync_auto_creates_accounts_with_inferred_types(db):
    """Unlinked source accounts are created automatically — no manual entry."""
    hh, user, inst, checking, credit = _sync_fixture(db)
    provider = FakeSimpleFin([
        _source_account("Acct-2002", "Rewards Credit Card", "920.55", date(2026, 8, 10),
                        [{"id": "tx-3", "date": date(2026, 8, 9), "amount": "-15.49", "payee": None}]),
        _source_account("Acct-9999", "Brokerage - Joint", "5000.00", date(2026, 8, 10), []),
        _source_account("Acct-7777", "House Savings", "100.00", date(2026, 8, 10), []),
    ])

    summary = sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)
    created = summary["accounts_created"]
    assert len(created) == 2, summary
    by_source = {c["source_id"]: c for c in created}
    assert by_source["Acct-9999"]["inferred_type"] == "brokerage"
    assert by_source["Acct-7777"]["inferred_type"] == "savings"
    assert summary["unmatched_source_accounts"] == []
    assert summary["transactions_imported"] == 1

    # Credit card account (linked) still gets sign normalization.
    assert float(credit.current_balance) == -920.55

    # New brokerage account exists with correct linkage.
    new_account = db.scalar(select(FinancialAccount).where(
        FinancialAccount.source_account_id == "Acct-9999"
    ))
    assert new_account is not None
    assert new_account.type == "brokerage"
    assert new_account.institution_id == inst.id
    assert float(new_account.current_balance) == 5000.00

    # Re-sync is idempotent: no duplicate accounts.
    summary2 = sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)
    assert summary2["accounts_created"] == []
    assert summary2["accounts_synced"] == 3
    count = len(db.scalars(select(FinancialAccount).where(
        FinancialAccount.institution_id == inst.id
    )).all())
    assert count == 4  # checking + credit (fixture) + brokerage + savings (auto-created)


def test_provider_keeps_the_reporting_bank_per_account(db):
    """One bridge connection can report accounts from several banks."""
    payload = {
        "errors": [],
        "accounts": [
            {"org": {"name": "PNC Bank", "domain": "pnc.com", "url": "https://www.pnc.com"},
             "id": "A1", "name": "PNC Checking", "currency": "USD", "balance": "10.00",
             "balance-date": 1755222000, "transactions": []},
            # Older bridges send only a domain.
            {"org": {"domain": "www.ally.com"},
             "id": "A2", "name": "Ally Savings", "currency": "USD", "balance": "20.00",
             "balance-date": 1755222000, "transactions": []},
            {"id": "A3", "name": "No org", "currency": "USD", "balance": "0.00",
             "balance-date": 1755222000, "transactions": []},
        ],
    }
    hh = Household(name="T")
    db.add(hh)
    db.flush()
    inst = Institution(
        household_id=hh.id, name="PNC", connector_type="simplefin",
        connector_config_encrypted=encrypt_json({"setup_token": "demo-setup-token"}),
    )
    db.add(inst)
    db.commit()

    provider = SimpleFinProvider(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload, request=request))
    )
    accounts = provider.fetch(inst).source_accounts

    assert accounts[0].org_name == "PNC Bank"
    assert accounts[0].org_domain == "pnc.com"
    assert accounts[0].org_url == "https://www.pnc.com"
    assert accounts[1].org_name == "Ally"  # title-cased from the domain
    assert accounts[1].org_url == "https://www.ally.com"
    assert accounts[2].org_name is None


def test_sync_files_each_account_under_its_reported_bank(db):
    """A multi-bank bridge must not label every account with one bank."""
    hh, user, inst, checking, _credit = _sync_fixture(db)
    inst.name = "PNC"
    db.commit()
    provider = FakeSimpleFin([
        # Same bank as the connection: stays on the connection itself.
        _source_account("Acct-1001", "PNC High Yield Savings", "100.00", date(2026, 8, 10), [],
                        org_name="PNC Bank", org_domain="pnc.com"),
        # A different bank in the same bridge: its own institution row.
        _source_account("Acct-2002", "Mastercard Savings Plan", "200.00", date(2026, 8, 10), [],
                        org_name="Ally Bank", org_domain="ally.com"),
    ])

    summary = sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)
    assert summary["unmatched_source_accounts"] == []

    ally = db.scalar(select(Institution).where(Institution.name == "Ally Bank"))
    assert ally is not None
    assert ally.parent_institution_id == inst.id
    assert ally.website == "https://ally.com"

    db.refresh(checking)
    assert checking.institution_id == inst.id  # reported bank == connection bank
    db.refresh(_credit)
    assert _credit.institution_id == ally.id  # pre-existing PNC row was moved
    assert summary["accounts_reassigned"][0]["institution_name"] == "Ally Bank"

    # Re-sync is idempotent: one institution per bank, no duplicate accounts.
    summary2 = sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)
    assert summary2["accounts_created"] == []
    assert summary2["accounts_reassigned"] == []
    assert len(db.scalars(select(Institution)).all()) == 2
    assert len(db.scalars(select(FinancialAccount)).all()) == 2


def test_sync_never_overwrites_a_manual_institution_choice(db):
    hh, user, inst, checking, _credit = _sync_fixture(db)
    inst.name = "PNC"
    manual = Institution(household_id=hh.id, name="Manual Broker", connector_type="csv")
    db.add(manual)
    db.flush()
    checking.institution_id = manual.id
    db.commit()
    provider = FakeSimpleFin([
        _source_account("Acct-1001", "Checking", "100.00", date(2026, 8, 10), [],
                        org_name="Other Bank", org_domain="other.com"),
    ])

    sync_institution(db, household_id=hh.id, user=user, institution=inst, provider=provider)

    db.refresh(checking)
    assert checking.institution_id == manual.id
    # And no duplicate copy of the same source account was created.
    assert db.scalars(select(FinancialAccount).where(
        FinancialAccount.source_account_id == "Acct-1001"
    )).all() == [checking]


def test_infer_account_type_rules():
    from app.services.sync import infer_account_type

    cases = [
        ("Everyday Checking", "checking"),
        ("Primary CHEQUING", "checking"),
        ("Debit Card Account", "checking"),
        ("High-Yield Savings", "savings"),
        ("Rewards Credit Card", "credit_card"),
        ("Visa Credit", "credit_card"),
        # Card brands in a card name, still after the deposit keywords.
        ("Chase Sapphire Preferred (8902)", "credit_card"),
        ("Amex Platinum", "credit_card"),
        ("Mastercard Savings Plan (3008)", "savings"),
        ("Visa Money Market", "money_market"),
        ("Money Market Sweep", "money_market"),
        ("12-Month CD", "certificate_of_deposit"),
        ("Certificate of Deposit 6mo", "certificate_of_deposit"),
        ("Home Mortgage", "mortgage"),
        ("Auto Loan", "loan"),
        ("HELOC Line", "loan"),
        ("Health Savings Account", "hsa"),
        ("Company 401k", "retirement"),
        ("Roth IRA", "retirement"),
        ("Brokerage - Joint", "brokerage"),
        ("Investment Account", "brokerage"),
        ("Something Completely Unusual", "other_asset"),
    ]
    for name, expected in cases:
        assert infer_account_type(name) == expected, name



def test_update_account_type_renormalizes_balance(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    resp = client.post("/api/accounts", json={
        "name": "Mystery Account",
        "type": "checking",
        "current_balance": 900,
    })
    account_id = resp.json()["id"]

    # Correcting an inferred type to a liability flips the sign.
    updated = client.patch(f"/api/accounts/{account_id}", json={"type": "credit_card"})
    assert updated.status_code == 200
    assert updated.json()["type"] == "credit_card"
    assert updated.json()["current_balance"] == -900.0

    # And back to an asset restores the positive sign.
    updated2 = client.patch(f"/api/accounts/{account_id}", json={"type": "checking"})
    assert updated2.json()["current_balance"] == 900.0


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

    # Configure with an already-claimed access URL: encrypted, never returned,
    # and the institution is switched to the simplefin connector.
    access_url = "https://sf-user:sf-pass@beta-bridge.simplefin.org/simplefin"
    resp = client.put(f"/api/institutions/{inst.id}/connector-config",
                      json={"setup_token": access_url})
    assert resp.status_code == 200
    assert resp.json()["claimed"] is False
    db.expire_all()
    stored = db.get(Institution, inst.id)
    assert decrypt_json(stored.connector_config_encrypted)["access_url"] == access_url
    assert stored.connector_type == "simplefin"

    status = client.get(f"/api/institutions/{inst.id}/connector-status").json()
    assert status["configured"] is True
    assert status["connector"] == "simplefin"
    assert status["credential"] == "access_url"
    assert "sf-pass" not in str(status)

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
    def never_claim(*_args, **_kwargs):
        raise AssertionError("must not claim a setup token without an encryption key")

    monkeypatch.setattr("app.api.connectors.claim_setup_token", never_claim)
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


# ---- Setup-token claim handshake -------------------------------------------

ACCESS_URL = "https://sf-user:sf-pass@beta-bridge.simplefin.org/simplefin"


def test_split_access_url_extracts_credentials():
    base, user, password, path = split_access_url(ACCESS_URL)
    assert base == "https://beta-bridge.simplefin.org"
    assert (user, password, path) == ("sf-user", "sf-pass", "/simplefin")

    base, user, password, path = split_access_url("https://u-1:p%40ss@host.example:8443/bridge")
    assert base == "https://host.example:8443"
    assert (user, password, path) == ("u-1", "p@ss", "/bridge")

    # No credentials in the URL: we cannot authenticate, so refuse it.
    with pytest.raises(SimpleFinError, match="must carry credentials"):
        split_access_url("https://beta-bridge.simplefin.org/simplefin")


CLAIM_URL = "https://beta-bridge.simplefin.org/simplefin/claim/43D758717876C0092AB3690B90C5417E3BB3EB83"
BASE64_TOKEN = base64.b64encode(CLAIM_URL.encode()).decode()


def test_decode_setup_token_unwraps_the_base64_claim_url():
    assert decode_setup_token(BASE64_TOKEN) == CLAIM_URL
    # Pasting a wrapped token must still work: whitespace is not part of it.
    wrapped = "\n".join([BASE64_TOKEN[:40], BASE64_TOKEN[40:]])
    assert decode_setup_token(wrapped) == CLAIM_URL
    # Not base64, or not a URL once decoded -> None, so callers can complain.
    assert decode_setup_token("https://bridge/simplefin/claim/abc") is None
    assert decode_setup_token("not base64 at all !!!") is None


def test_claim_setup_token_decodes_then_posts_with_the_token_as_username():
    """The real bridge contract, observed end to end:
    base64 token -> decoded claim URL -> POST with the *base64* token as the
    basic-auth username -> 200 with an access URL in the body."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, text=ACCESS_URL + "\n")

    result = claim_setup_token(BASE64_TOKEN, transport=httpx.MockTransport(handler))

    assert result == ACCESS_URL
    assert seen["method"] == "POST"
    assert seen["url"] == CLAIM_URL  # the decoded URL, not the base64 blob
    expected = base64.b64encode(f"{BASE64_TOKEN}:".encode()).decode()
    assert seen["auth"] == f"Basic {expected}"


def test_claim_setup_token_reports_a_spent_token():
    def already_claimed(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="Forbidden (was it already claimed?)")

    with pytest.raises(SimpleFinError, match="already claimed"):
        claim_setup_token(BASE64_TOKEN, transport=httpx.MockTransport(already_claimed))


def test_claim_setup_token_rejects_input_that_is_not_a_token():
    with pytest.raises(SimpleFinError, match="does not look like a SimpleFIN setup token"):
        claim_setup_token("definitely not a token")


def test_claim_setup_token_reports_a_response_without_an_access_url():
    def html(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>nope</html>")

    with pytest.raises(SimpleFinError, match="without an access URL"):
        claim_setup_token(BASE64_TOKEN, transport=httpx.MockTransport(html))


def test_claim_setup_token_reports_server_errors():
    def boom(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="backend exploded")

    with pytest.raises(SimpleFinError, match=r"HTTP 500\): backend exploded"):
        claim_setup_token(BASE64_TOKEN, transport=httpx.MockTransport(boom))


def _institution_with_config(db, config):
    household = Household(name="T")
    db.add(household)
    db.flush()
    inst = Institution(household_id=household.id, name="Bank", connector_type="simplefin",
                       connector_config_encrypted=encrypt_json(config))
    db.add(inst)
    db.commit()
    return inst


def test_provider_fetches_with_the_access_url_credentials(db):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.url.host
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        return _transport_handler(request)

    provider = SimpleFinProvider(transport=httpx.MockTransport(handler))
    result = provider.fetch(_institution_with_config(db, {"access_url": ACCESS_URL}))

    assert len(result.source_accounts) == 2
    assert seen["host"] == "beta-bridge.simplefin.org"
    assert seen["path"] == "/simplefin/accounts"
    expected = base64.b64encode(b"sf-user:sf-pass").decode()
    assert seen["auth"] == f"Basic {expected}"


def test_provider_still_accepts_a_legacy_setup_token_config(db):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        seen["auth"] = request.headers.get("authorization")
        return _transport_handler(request)

    provider = SimpleFinProvider(base_url="https://legacy.example", transport=httpx.MockTransport(handler))
    provider.fetch(_institution_with_config(db, {"setup_token": "legacy-token"}))

    assert seen["url"].copy_with(query=None) == "https://legacy.example/simplefin/accounts"
    expected = base64.b64encode(b"legacy-token:").decode()
    assert seen["auth"] == f"Basic {expected}"


def test_connector_config_claims_a_setup_token_at_save_time(client, db, monkeypatch):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])

    inst = Institution(household_id=household_id, name="Example Bank", connector_type="csv")
    db.add(inst)
    db.commit()

    claimed = {}

    def fake_claim(token, **_kwargs):
        claimed["token"] = token
        return ACCESS_URL

    monkeypatch.setattr("app.api.connectors.claim_setup_token", fake_claim)

    resp = client.put(f"/api/institutions/{inst.id}/connector-config",
                      json={"setup_token": BASE64_TOKEN})
    assert resp.status_code == 200
    assert resp.json() == {"configured": True, "connector": "simplefin", "claimed": True}
    assert claimed["token"] == BASE64_TOKEN

    db.expire_all()
    stored = db.get(Institution, inst.id)
    config = decrypt_json(stored.connector_config_encrypted)
    # The single-use setup token is exchanged, never persisted.
    assert config["access_url"] == ACCESS_URL
    assert "setup_token" not in config
    assert stored.connector_type == "simplefin"

    status = client.get(f"/api/institutions/{inst.id}/connector-status").json()
    assert status["credential"] == "access_url"
    assert "sf-pass" not in str(status)


def test_connector_config_rejects_a_setup_token_the_bridge_refuses(client, db, monkeypatch):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    inst = Institution(household_id=household_id, name="Bank", connector_type="csv")
    db.add(inst)
    db.commit()

    def refuse(_token, **_kwargs):
        raise SimpleFinError("SimpleFIN rejected the setup token (HTTP 401).")

    monkeypatch.setattr("app.api.connectors.claim_setup_token", refuse)
    resp = client.put(f"/api/institutions/{inst.id}/connector-config",
                      json={"setup_token": BASE64_TOKEN})
    assert resp.status_code == 400
    assert "rejected the setup token" in resp.json()["detail"]

    db.expire_all()
    stored = db.get(Institution, inst.id)
    assert stored.connector_config_encrypted is None
    assert stored.connector_type == "csv"


def test_connector_status_reports_a_legacy_setup_token(client, db):
    data = register_bootstrap(client)
    household_id = uuid.UUID(data["user"]["household_id"])
    inst = Institution(household_id=household_id, name="Old", connector_type="simplefin",
                       connector_config_encrypted=encrypt_json({"setup_token": "legacy-token"}))
    db.add(inst)
    db.commit()

    status = client.get(f"/api/institutions/{inst.id}/connector-status").json()
    assert status["configured"] is True
    assert status["credential"] == "setup_token"
    assert "legacy-token" not in str(status)

def test_fetch_explains_an_unconnected_bridge(db):
    """Real bridge behaviour: 400 + {"errors": ["No connections available."]}."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"errors": ["No connections available."], "accounts": []},
            request=request,
        )

    provider = SimpleFinProvider(transport=httpx.MockTransport(handler))
    with pytest.raises(SimpleFinError, match="Connect your bank at the SimpleFIN bridge"):
        provider.fetch(_institution_with_config(db, {"access_url": ACCESS_URL}))


def test_fetch_understands_the_version_2_error_shape(db):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"errlist": [{"code": "gen.", "msg": "No connections available."}], "accounts": []},
            request=request,
        )

    provider = SimpleFinProvider(transport=httpx.MockTransport(handler))
    with pytest.raises(SimpleFinError, match="no bank connections"):
        provider.fetch(_institution_with_config(db, {"access_url": ACCESS_URL}))


def test_fetch_keeps_partial_accounts_and_reports_per_connection_errors(db):
    payload = dict(SAMPLE_PAYLOAD)
    payload["errors"] = ["Acct-9001: institution login expired"]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload, request=request)

    provider = SimpleFinProvider(transport=httpx.MockTransport(handler))
    result = provider.fetch(_institution_with_config(db, {"access_url": ACCESS_URL}))
    assert len(result.source_accounts) == 2
    assert result.errors == ["Acct-9001: institution login expired"]


def test_undecryptable_config_explains_itself_and_can_be_replaced(client, db, monkeypatch):
    """A rotated ENCRYPTION_KEY must not be a dead end: say what happened, then re-key."""
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])

    # Written by a different key — the exact shape a rotated key leaves behind.
    from cryptography.fernet import Fernet

    foreign_blob = (
        Fernet(Fernet.generate_key())
        .encrypt(b'{"access_url": "https://old:secret@beta-bridge.simplefin.org/simplefin"}')
        .decode()
    )
    inst = Institution(
        household_id=household_id,
        name="PNC",
        connector_type="simplefin",
        connector_config_encrypted=foreign_blob,
    )
    db.add(inst)
    db.commit()

    status = client.get(f"/api/institutions/{inst.id}/connector-status").json()
    assert status["credential"] == "unreadable"
    assert "secret" not in str(status)

    # Sync fails with an explanation a person can act on, not a stack-trace string.
    resp = client.post(f"/api/institutions/{inst.id}/sync")
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "ENCRYPTION_KEY changed" in detail
    assert "Settings → Connectors" in detail

    # Pasting the access URL again re-encrypts it under the current key.
    fresh = "https://new-user:new-pass@beta-bridge.simplefin.org/simplefin"
    assert (
        client.put(f"/api/institutions/{inst.id}/connector-config", json={"setup_token": fresh}).status_code
        == 200
    )
    db.expire_all()
    row = db.get(Institution, inst.id)
    assert decrypt_json(row.connector_config_encrypted)["access_url"] == fresh
    assert client.get(f"/api/institutions/{inst.id}/connector-status").json()["credential"] == "access_url"


def test_startup_audit_names_undecryptable_institutions(db):
    """The audit is what turns a silent key rotation into a visible error."""
    from cryptography.fernet import Fernet

    from app.security.encryption import audit_stored_secrets

    household = Household(name="Audit")
    db.add(household)
    db.flush()
    db.add_all(
        [
            Institution(household_id=household.id, name="Good", connector_type="simplefin",
                        connector_config_encrypted=encrypt_json({"access_url": "https://u:p@h/simplefin"})),
            Institution(household_id=household.id, name="Orphaned", connector_type="simplefin",
                        connector_config_encrypted=Fernet(Fernet.generate_key())
                        .encrypt(b'{"access_url": "https://u:p@h/simplefin"}')
                        .decode()),
        ]
    )
    db.commit()

    report = audit_stored_secrets(db)

    assert report["readable"] == 1
    assert len(report["unreadable"]) == 1
    assert report["unreadable"][0].startswith("Orphaned")


def test_refused_access_url_tells_you_to_claim_a_new_token():
    """A 403 from the data endpoint means the access URL died, not that sync is broken."""
    from app.imports.simplefin_provider import _friendly_error

    message = _friendly_error(["Forbidden"], 403)

    assert "refused this access URL (HTTP 403)" in message
    assert "create a fresh setup token" in message
