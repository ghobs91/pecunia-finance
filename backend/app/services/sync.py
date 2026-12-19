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
from datetime import UTC, date, datetime, timedelta

from app.config import settings
from app.imports.providers import get_provider
from app.imports.simplefin_provider import SimpleFinFetchResult, SimpleFinSourceAccount
from app.logging_conf import get_logger
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import User
from app.models.imports import ImportBatch
from app.security.encryption import SecretUnreadable, decrypt_json, encrypt_json
from app.services.imports import commit_raw_transactions
from sqlalchemy import func, select
from sqlalchemy.orm import Session

log = get_logger("pecunia.connectors.sync")

# Re-read a few days before the previous sync so transactions that post late
# (weekends, holds) are still picked up. Duplicates are detected idempotently.
SYNC_OVERLAP_DAYS = 3

# Connector-config key recording that this connection's history was backfilled.
# Without it, a connection that already had a batch from before the date-window
# fix would only ever re-read the last few days and never fetch its past.
HISTORY_START_KEY = "history_start"


def normalize_balance(account: FinancialAccount, raw_balance: float) -> float:
    """Enforce the canonical sign convention: liability balances negative.

    SimpleFIN reports credit-card balances as positive amounts owed, so a
    positive value on a liability account is negated. A negative value on
    a liability account (credit balance) is kept as-is.
    """
    if account.is_liability and raw_balance > 0:
        return -raw_balance
    return raw_balance


# Ordered, case-insensitive name heuristics. First match wins.
_ACCOUNT_TYPE_RULES: list[tuple[str, str]] = [
    ("mortgage", "mortgage"),
    ("heloc", "loan"),
    ("loan", "loan"),
    ("hsa", "hsa"),
    ("health savings", "hsa"),
    ("401k", "retirement"),
    ("401 k", "retirement"),
    ("403b", "retirement"),
    ("ira", "retirement"),
    ("roth", "retirement"),
    ("retirement", "retirement"),
    ("brokerage", "brokerage"),
    ("invest", "brokerage"),
    ("529", "education_savings"),
    ("college savings", "education_savings"),
    ("college fund", "education_savings"),
    ("coverdell", "education_savings"),
    ("education savings", "education_savings"),
    ("credit", "credit_card"),
    ("debit card", "checking"),
    ("checking", "checking"),
    ("chequing", "checking"),
    ("money market", "money_market"),
    ("savings", "savings"),
    ("certificate of deposit", "certificate_of_deposit"),
    (" cd", "certificate_of_deposit"),
    # Card brands. These run last on purpose: a deposit account whose name also
    # carries a card brand ("Mastercard Savings Plan", "Visa Money Market")
    # must keep the deposit type it already matched above. Without these rules a
    # card like "Chase Sapphire Preferred" falls through to other_asset and its
    # negative balance is counted as an asset instead of a liability.
    ("sapphire", "credit_card"),
    ("amex", "credit_card"),
    ("american express", "credit_card"),
    ("mastercard", "credit_card"),
    ("visa", "credit_card"),
]


def infer_account_type(name: str) -> str:
    """Deterministic account-type inference from a source account name.

    SimpleFIN does not report account types, so names are matched against
    ordered keywords. The guess is stored on the account and can be
    corrected via the accounts API if the heuristic misfires.
    """
    lowered = f" {name.lower().strip()} "
    for keyword, account_type in _ACCOUNT_TYPE_RULES:
        if keyword in lowered:
            return account_type
    return "other_asset"


def resolve_source_institution(
    db: Session,
    *,
    household_id,
    connection: Institution,
    source: SimpleFinSourceAccount,
) -> Institution:
    """Return the institution that actually holds a connector source account.

    A SimpleFIN access URL can cover accounts at several banks, so the
    connection institution (the row that holds credentials) is not necessarily
    the right bank for every account. When the provider reports the account's
    `org`, use an institution with that name — reusing an existing household
    institution, creating a child of the connection otherwise. Without org data
    the account keeps the connection institution.
    """
    name = (source.org_name or "").strip()
    if not name:
        return connection
    connection_name = connection.name.strip().casefold()
    candidate = name.casefold()
    if candidate == connection_name or (
        len(connection_name) >= 3
        and (connection_name in candidate or candidate in connection_name)
    ):
        # "PNC" vs "PNC Bank": the connection is already named after this bank.
        return connection

    existing = db.scalar(
        select(Institution)
        .where(
            Institution.household_id == household_id,
            func.lower(Institution.name) == name.casefold(),
        )
        .limit(1)
    )
    if existing is not None:
        return existing

    child = Institution(
        household_id=household_id,
        name=name[:160],
        website=(
            source.org_url
            or (f"https://{source.org_domain}" if source.org_domain else "")
        )[:255]
        or None,
        connector_type=connection.connector_type,
        parent_institution_id=connection.id,
    )
    db.add(child)
    db.flush()
    log.info(
        "connector_bank_institution_created",
        institution=str(child.id),
        name=child.name,
        parent=str(connection.id),
        domain=source.org_domain,
    )
    return child


def _managed_by_connection(account: FinancialAccount, connection: Institution) -> bool:
    """True when the account is placed on this connector or on a bank it created."""
    if account.institution_id == connection.id:
        return True
    institution = account.institution
    return bool(institution and institution.parent_institution_id == connection.id)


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


def _read_connector_config(institution: Institution) -> dict | None:
    """Decrypted connector credentials; None when present but unreadable."""
    try:
        return decrypt_json(institution.connector_config_encrypted) or {}
    except SecretUnreadable:
        return None


def connector_config(institution: Institution) -> dict:
    return _read_connector_config(institution) or {}


def history_backfilled_through(institution: Institution) -> date | None:
    """Oldest day already covered for this connection, if a full backfill ran."""
    raw = connector_config(institution).get(HISTORY_START_KEY)
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def mark_history_backfilled(institution: Institution, start: date) -> None:
    """Record that history down to `start` was fetched (no-op if already set)."""
    config = _read_connector_config(institution)
    if config is None or config.get(HISTORY_START_KEY):
        # Never rewrite a config this key cannot open: the stored secret would
        # be replaced by the marker alone.
        return
    config[HISTORY_START_KEY] = start.isoformat()
    institution.connector_config_encrypted = encrypt_json(config)


def window_start_for(db: Session, institution: Institution) -> date:
    """First day the next sync must read.

    The bridge returns only today's transactions when a request carries no
    window, and only about the last 180 days at all, so:

    - until a full backfill is on record, read the whole configured lookback
      (first sync, or a connection upgraded from the date-less code);
    - afterwards re-read a few days before the last sync so late-posting
      transactions and downtime gaps are still covered, without re-downloading
      the whole lookback on every run.
    """
    today = datetime.now(UTC).date()
    floor = today - timedelta(days=settings.simplefin_lookback_days)
    if history_backfilled_through(institution) is None:
        return floor
    last_sync = db.scalar(
        select(ImportBatch.created_at)
        .where(ImportBatch.institution_id == institution.id)
        .order_by(ImportBatch.created_at.desc())
        .limit(1)
    )
    if last_sync is None:
        return floor
    return max(floor, last_sync.date() - timedelta(days=SYNC_OVERLAP_DAYS))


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

    fetch_windowed = getattr(provider, "fetch_windowed", None)
    if callable(fetch_windowed):
        # Windowed providers need an explicit range: the bridge returns only
        # today's transactions when a request carries no dates.
        window_start = window_start_for(db, institution)
        result: SimpleFinFetchResult = fetch_windowed(
            institution, start_date=window_start
        )
        mark_history_backfilled(institution, window_start)
    else:
        result = provider.fetch(institution)  # type: ignore[attr-defined]
    # Match by source id across the whole household: accounts can live on a
    # bank institution created for them, not only on the connection institution.
    accounts = list(db.scalars(
        select(FinancialAccount).where(
            FinancialAccount.household_id == household_id,
            FinancialAccount.source_account_id.is_not(None),
        )
    ).all())
    by_source: dict[str, FinancialAccount] = {}
    for account in accounts:
        key = account.source_account_id
        if key is None:
            continue
        current = by_source.get(key)
        # Prefer a copy already owned by this connector over one attached elsewhere.
        if current is None or (
            _managed_by_connection(account, institution)
            and not _managed_by_connection(current, institution)
        ):
            by_source[key] = account

    summary = {
        "institution_id": str(institution.id),
        "connector": institution.connector_type,
        "synced_at": datetime.now(UTC).isoformat(),
        "provider_errors": result.errors,
        "source_accounts_found": len(result.source_accounts),
        "accounts_synced": 0,
        "accounts_created": [],
        "transactions_imported": 0,
        "transactions_duplicate": 0,
        "transaction_errors": 0,
        "balances_updated": 0,
        "accounts_reassigned": [],
        "unmatched_source_accounts": [],
    }

    for source in result.source_accounts:
        internal = by_source.get(source.source_id)
        if internal is None:
            # Auto-create the account from the connector data. No manual
            # account entry required — the type is inferred from the name.
            if not source.source_id or source.source_id in by_source:
                summary["unmatched_source_accounts"].append(
                    {
                        "source_id": source.source_id,
                        "name": source.name,
                        "reason": "missing or duplicate source account id",
                    }
                )
                continue
            inferred_type = infer_account_type(source.name)
            target_institution = resolve_source_institution(
                db, household_id=household_id, connection=institution, source=source
            )
            internal = FinancialAccount(
                household_id=household_id,
                institution_id=target_institution.id,
                name=source.name.strip()[:160] or "Imported account",
                type=inferred_type,
                currency=source.currency or "USD",
                source_account_id=source.source_id,
            )
            db.add(internal)
            db.flush()
            by_source[source.source_id] = internal
            summary["accounts_created"].append(
                {
                    "account_id": str(internal.id),
                    "name": internal.name,
                    "source_id": source.source_id,
                    "inferred_type": inferred_type,
                    "balance": str(source.balance) if source.balance is not None else None,
                    "balance_date": source.balance_date.isoformat() if source.balance_date else None,
                }
            )
            log.info(
                "connector_account_created",
                institution=str(institution.id),
                account=str(internal.id),
                source_id=source.source_id,
                inferred_type=inferred_type,
                bank=target_institution.name,
            )
        else:
            target_institution = resolve_source_institution(
                db, household_id=household_id, connection=institution, source=source
            )
            if (
                target_institution.id != internal.institution_id
                and _managed_by_connection(internal, institution)
            ):
                # Place connector-managed accounts on their reported bank. A
                # manual institution choice is never overwritten because such
                # an account no longer belongs to this connector.
                log.info(
                    "connector_account_reassigned",
                    account=str(internal.id),
                    source_id=source.source_id,
                    from_institution=str(internal.institution_id),
                    to_institution=str(target_institution.id),
                    bank=target_institution.name,
                )
                summary["accounts_reassigned"].append(
                    {
                        "account_id": str(internal.id),
                        "name": internal.name,
                        "institution_id": str(target_institution.id),
                        "institution_name": target_institution.name,
                    }
                )
                internal.institution_id = target_institution.id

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
