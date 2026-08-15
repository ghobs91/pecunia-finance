"""Connector sync: pull provider data into the canonical store.

Routes provider source accounts to internal financial accounts via
`financial_account.source_account_id`, commits transactions through the
canonical idempotent pipeline, and upserts balance snapshots with
Pecunia's sign convention (liabilities negative).

This is the only write path for connector data; providers never touch
the database directly.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from app.imports.providers import get_provider
from app.imports.simplefin_provider import SimpleFinFetchResult
from app.logging_conf import get_logger
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import User
from app.services.imports import commit_raw_transactions
from sqlalchemy import select
from sqlalchemy.orm import Session

log = get_logger("pecunia.connectors.sync")


def normalize_balance(account: FinancialAccount, raw_balance: float) -> float:
    """Enforce the canonical sign convention: liability balances negative.

    SimpleFIN reports credit-card balances as positive amounts owed, so a
    positive value on a liability account is negated. A negative value on
    a liability account (credit balance) is kept as-is.
    """
    if account.is_liability and raw_balance > 0:
        return -raw_balance
    return raw_balance


def upsert_balance_snapshot(
    db: Session,
    *,
    account: FinancialAccount,
    as_of_date: date,
    balance: float,
    source: str,
    import_batch_id: uuid.UUID | None = None,
) -> AccountBalanceSnapshot:
    """One snapshot per (account, date); re-syncs overwrite the same date."""
    existing = db.scalar(
        select(AccountBalanceSnapshot).where(
            AccountBalanceSnapshot.account_id == account.id,
            AccountBalanceSnapshot.as_of_date == as_of_date,
        )
    )
    if existing:
        existing.balance = balance
        existing.source = source
        if import_batch_id:
            existing.import_batch_id = import_batch_id
        snap = existing
    else:
        snap = AccountBalanceSnapshot(
            account_id=account.id,
            as_of_date=as_of_date,
            balance=balance,
            source=source,
            import_batch_id=import_batch_id,
        )
        db.add(snap)
    # Keep the account's latest balance fresh when this is the newest snapshot.
    db.flush()
    newest = db.scalar(
        select(AccountBalanceSnapshot.as_of_date)
        .where(AccountBalanceSnapshot.account_id == account.id)
        .order_by(AccountBalanceSnapshot.as_of_date.desc())
        .limit(1)
    )
    if newest is not None and as_of_date >= newest:
        account.current_balance = balance
    return snap


def sync_institution(
    db: Session,
    *,
    household_id,
    user: User,
    institution: Institution,
    provider=None,
) -> dict:
    """Sync one institution through its connector. Returns a JSON-safe summary.

    Pass `provider` explicitly in tests; production resolves it from the
    registry by institution.connector_type.
    """
    provider = provider or get_provider(institution.connector_type)
    if provider is None:
        raise ValueError(f"No provider registered for connector type '{institution.connector_type}'")

    result: SimpleFinFetchResult = provider.fetch(institution)  # type: ignore[attr-defined]

    accounts = list(db.scalars(
        select(FinancialAccount).where(
            FinancialAccount.household_id == household_id,
            FinancialAccount.institution_id == institution.id,
        )
    ).all())
    by_source = {a.source_account_id: a for a in accounts if a.source_account_id}

    summary = {
        "institution_id": str(institution.id),
        "connector": institution.connector_type,
        "synced_at": datetime.now(UTC).isoformat(),
        "provider_errors": result.errors,
        "source_accounts_found": len(result.source_accounts),
        "accounts_synced": 0,
        "transactions_imported": 0,
        "transactions_duplicate": 0,
        "transaction_errors": 0,
        "balances_updated": 0,
        "unmatched_source_accounts": [],
    }

    for source in result.source_accounts:
        internal = by_source.get(source.source_id)
        if internal is None:
            summary["unmatched_source_accounts"].append(
                {
                    "source_id": source.source_id,
                    "name": source.name,
                    "currency": source.currency,
                    "balance": str(source.balance) if source.balance is not None else None,
                    "balance_date": source.balance_date.isoformat() if source.balance_date else None,
                    "transaction_count": len(source.raw_transactions),
                }
            )
            continue

        batch = commit_raw_transactions(
            db,
            household_id=household_id,
            user=user,
            source_type=institution.connector_type,
            file_name=f"{institution.name} :: {source.name}",
            account_id=str(internal.id),
            institution_id=str(institution.id),
            items=[(raw, None) for raw in source.raw_transactions],
        )
        summary["accounts_synced"] += 1
        summary["transactions_imported"] += batch.rows_imported
        summary["transactions_duplicate"] += batch.rows_duplicate
        summary["transaction_errors"] += batch.rows_error

        if source.balance is not None and source.balance_date is not None:
            upsert_balance_snapshot(
                db,
                account=internal,
                as_of_date=source.balance_date,
                balance=normalize_balance(internal, float(source.balance)),
                source=institution.connector_type,
                import_batch_id=batch.id,
            )
            summary["balances_updated"] += 1
            db.commit()

    db.commit()
    log.info(
        "connector_sync_complete",
        institution=str(institution.id),
        connector=institution.connector_type,
        imported=summary["transactions_imported"],
        duplicates=summary["transactions_duplicate"],
        unmatched=len(summary["unmatched_source_accounts"]),
    )
    return summary
