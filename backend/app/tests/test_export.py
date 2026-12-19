"""Backup export: household isolation, secret stripping, and encryption round-trip."""

from datetime import date

import pytest

from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import Household
from app.models.imports import ImportBatch, ImportMapping, ImportRecord
from app.models.investments import (
    InvestmentHoldingSnapshot,
    InvestmentSecurity,
    InvestmentTransaction,
)
from app.models.planning import (
    AssetAllocationTarget,
    Budget,
    CashReservePolicy,
    FinancialGoal,
    FundLabel,
    HouseholdProfile,
)
from app.models.properties import Property, PropertyValuation
from app.models.transactions import (
    CategorizationRule,
    Category,
    Merchant,
    RecurringTransactionRule,
    Transaction,
    TransactionSplit,
)
from app.services.export import (
    EXPORT_MODELS,
    decrypt_export,
    encrypt_export,
    export_normalized_data,
)


def _populate(db, name: str) -> dict:
    """One row in every exported table, owned by a fresh household."""
    household = Household(name=name)
    db.add(household)
    db.flush()

    institution = Institution(
        household_id=household.id,
        name=f"{name} Bank",
        connector_config_encrypted="ciphertext-should-never-leave",
    )
    db.add(institution)
    db.flush()

    account = FinancialAccount(
        household_id=household.id,
        institution_id=institution.id,
        name=f"{name} Checking",
        type="checking",
    )
    db.add(account)
    db.flush()

    snapshot = AccountBalanceSnapshot(
        account_id=account.id, as_of_date=date(2026, 1, 1), balance=1000
    )
    category = Category(household_id=household.id, name=f"{name} Groceries", kind="expense")
    db.add_all([snapshot, category])
    db.flush()

    merchant = Merchant(
        household_id=household.id,
        name=f"{name} Market",
        normalized_name=f"{name.lower()} market",
        default_category_id=category.id,
    )
    db.add(merchant)
    db.flush()

    transaction = Transaction(
        household_id=household.id,
        account_id=account.id,
        posted_date=date(2026, 1, 2),
        amount=-42.5,
        merchant_id=merchant.id,
        category_id=category.id,
        payee=f"{name} Market",
    )
    db.add(transaction)
    db.flush()

    split = TransactionSplit(
        transaction_id=transaction.id, category_id=category.id, amount=-42.5
    )
    recurring = RecurringTransactionRule(
        household_id=household.id, frequency="monthly", description_pattern=f"{name} rent"
    )
    rule = CategorizationRule(
        household_id=household.id,
        category_id=category.id,
        description_pattern=f"{name} market",
    )
    security = InvestmentSecurity(household_id=household.id, name=f"{name} Fund")
    db.add_all([split, recurring, rule, security])
    db.flush()

    holding = InvestmentHoldingSnapshot(
        account_id=account.id,
        security_id=security.id,
        as_of_date=date(2026, 1, 1),
        quantity=10,
    )
    investment_txn = InvestmentTransaction(
        household_id=household.id,
        account_id=account.id,
        security_id=security.id,
        trade_date=date(2026, 1, 3),
        type="buy",
    )
    batch = ImportBatch(household_id=household.id, source_type="csv", rows_total=1)
    db.add_all([holding, investment_txn, batch])
    db.flush()

    record = ImportRecord(
        batch_id=batch.id, row_number=1, raw_data={"memo": name}, status="imported"
    )
    mapping = ImportMapping(household_id=household.id, name=f"{name} mapping", config={})
    goal = FinancialGoal(household_id=household.id, name=f"{name} goal")
    policy = CashReservePolicy(household_id=household.id)
    allocation = AssetAllocationTarget(
        household_id=household.id,
        name=f"{name} allocation",
        asset_class="us_equity",
        target_percent=0.6,
    )
    profile = HouseholdProfile(household_id=household.id)
    budget = Budget(household_id=household.id, name=f"{name} budget", amount=500)
    label = FundLabel(household_id=household.id, asset_class="us_equity", label="VTI")
    prop = Property(
        household_id=household.id,
        name=f"{name} Home",
        address_line1="1 Test St",
        city="Testville",
        state="TS",
        postal_code="00000",
    )
    db.add_all([record, mapping, goal, policy, allocation, profile, budget, label, prop])
    db.flush()

    valuation = PropertyValuation(
        property_id=prop.id,
        as_of_date=date(2026, 1, 1),
        market_value=500000,
        source="manual",
    )
    db.add(valuation)
    db.flush()

    # Keep the household's own secret-bearing column set so the test proves it
    # is stripped even when present.
    household.realty_config_encrypted = "realty-ciphertext-should-never-leave"
    db.flush()
    db.commit()

    return {
        "household": household.id,
        "institution": institution.id,
        "financial_account": account.id,
        "account_balance_snapshot": snapshot.id,
        "category": category.id,
        "merchant": merchant.id,
        "transaction": transaction.id,
        "transaction_split": split.id,
        "recurring_transaction_rule": recurring.id,
        "categorization_rule": rule.id,
        "investment_security": security.id,
        "investment_holding_snapshot": holding.id,
        "investment_transaction": investment_txn.id,
        "import_batch": batch.id,
        "import_record": record.id,
        "import_mapping": mapping.id,
        "financial_goal": goal.id,
        "cash_reserve_policy": policy.id,
        "asset_allocation_target": allocation.id,
        "household_profile": profile.id,
        "budget": budget.id,
        "fund_label": label.id,
        "property": prop.id,
        "property_valuation": valuation.id,
    }


def test_export_contains_only_callers_household(db):
    owned = _populate(db, "Alpha")
    _populate(db, "Beta")

    payload = export_normalized_data(db, owned["household"])
    tables = payload["tables"]

    # Every model in the export list is present and carries exactly the caller's
    # row ids — the test iterates EXPORT_MODELS instead of a hand-picked subset.
    assert {model.__tablename__ for model in EXPORT_MODELS} == set(tables)
    for table, expected_id in owned.items():
        ids = {row["id"] for row in tables[table]}
        assert ids == {str(expected_id)}, f"{table} leaked or lost rows: {ids}"

    assert payload["household_id"] == str(owned["household"])
    assert payload["household"]["name"] == "Alpha"
    assert len(tables["household"]) == 1


def test_export_strips_credential_columns(db):
    owned = _populate(db, "Alpha")
    tables = export_normalized_data(db, owned["household"])["tables"]

    assert "realty_config_encrypted" not in tables["household"][0]
    assert "connector_config_encrypted" not in tables["institution"][0]


def test_encrypted_export_round_trips(db):
    owned = _populate(db, "Alpha")
    payload = export_normalized_data(db, owned["household"])

    blob = encrypt_export(payload, "correct horse battery")
    assert blob.startswith(b"PECUNIA1.")
    assert decrypt_export(blob, "correct horse battery") == payload

    with pytest.raises(Exception):
        decrypt_export(blob, "wrong passphrase")


def test_export_household_with_no_rows(db):
    """A household that has only just been created still yields a valid payload."""
    empty = Household(name="Empty")
    db.add(empty)
    db.commit()

    payload = export_normalized_data(db, empty.id)
    assert payload["household"]["name"] == "Empty"
    assert all(rows == [] for table, rows in payload["tables"].items() if table != "household")
    assert len(payload["tables"]["household"]) == 1
