"""Canonical import service: normalize, dedupe, persist.

This is the single write path from raw import data into the canonical
transaction store. All import sources (CSV today; Plaid/SimpleFIN/OFX
later) must go through here so deduplication and auditability stay in
one place.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import NamedTuple

from app.imports.csv_import import (
    CsvMappingConfig,
    RawTransaction,
    build_dedupe_hash,
    normalize_text,
    parse_row_to_raw,
)
from app.logging_conf import get_logger
from app.models.accounts import FinancialAccount
from app.models.entities import User
from app.models.imports import ImportBatch, ImportMapping, ImportRecord
from app.models.transactions import Category, Merchant, Transaction, TransactionSplit
from app.services.category_hints import hinted_category
from app.services.recognition import is_hinted_transfer, recognize_for_import
from sqlalchemy import select
from sqlalchemy.orm import Session

log = get_logger("pecunia.imports.service")


def find_existing_transaction(
    db: Session,
    household_id,
    account_id: str,
    raw: RawTransaction,
    *,
    dedupe_hash: str | None = None,
) -> Transaction | None:
    """Duplicate detection: external ID first, then the stable hash."""
    if raw.external_id:
        match = db.scalar(
            select(Transaction).where(
                Transaction.household_id == household_id,
                Transaction.account_id == account_id,
                Transaction.source_transaction_id == raw.external_id,
            )
        )
        if match:
            return match
    if dedupe_hash:
        return db.scalar(
            select(Transaction).where(
                Transaction.household_id == household_id,
                Transaction.account_id == account_id,
                Transaction.dedupe_hash == dedupe_hash,
            )
        )
    return None


# Overlapping sources (a bank CSV imported after a connector sync, or vice
# versa) describe the same transaction differently: "OSV PAYROLL ACH CREDIT"
# from the bridge vs "MASTERCARD I-OSV PAYROLL082 ACH CREDIT" from the CSV.
# The description hash cannot see that, so a second pass matches on account +
# signed amount + posting date and refuses to create a twin.
DEDUPE_DATE_SLACK_DAYS = 1
_TOKEN_MIN_LENGTH = 3


def _description_tokens(*texts: str | None) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        tokens.update(
            word for word in normalize_text(text).split() if len(word) >= _TOKEN_MIN_LENGTH
        )
    return tokens


def find_overlapping_source_duplicate(
    db: Session,
    household_id,
    account_id,
    raw: RawTransaction,
) -> Transaction | None:
    """Match a row against the same account's stored rows by amount + date.

    Only used after the exact hash lookup failed. Every candidate must share a
    description token as well as the amount and date. Amount + date alone is
    not evidence: two different merchants charging the same amount on adjacent
    days is an ordinary occurrence, and collapsing them silently loses a real
    transaction (and invents another). When nothing overlaps on text the row is
    inserted and the household sees it — a visible duplicate can be dismissed,
    a swallowed charge cannot be recovered.
    """
    if raw.posted_date is None or raw.amount is None:
        return None
    incoming = _description_tokens(raw.payee, raw.description)
    if not incoming:
        return None
    tolerance = timedelta(days=DEDUPE_DATE_SLACK_DAYS)
    candidates = list(
        db.scalars(
            select(Transaction).where(
                Transaction.household_id == household_id,
                Transaction.account_id == account_id,
                Transaction.posted_date >= raw.posted_date - tolerance,
                Transaction.posted_date <= raw.posted_date + tolerance,
                Transaction.amount == Decimal(str(raw.amount)).quantize(Decimal("0.01")),
            )
        )
    )
    best: Transaction | None = None
    best_score = 0
    for candidate in candidates:
        score = len(incoming & _description_tokens(candidate.payee, candidate.original_description))
        if score > best_score:
            best, best_score = candidate, score
    return best


class DuplicateMatch(NamedTuple):
    """A stored row the incoming row probably restates.

    ``duplicate`` is exact (external id or dedupe hash); ``probable`` is the
    amount + date + shared-description heuristic. The distinction decides
    whether a correction is applied (exact only) and is surfaced to the UI.
    """

    transaction: Transaction
    kind: str


def find_duplicate(
    db: Session,
    household_id,
    account_id,
    raw: RawTransaction,
    *,
    dedupe_hash: str | None = None,
) -> DuplicateMatch | None:
    """Duplicate lookup shared by the preview and the commit path."""
    exact = find_existing_transaction(db, household_id, account_id, raw, dedupe_hash=dedupe_hash)
    if exact is not None:
        return DuplicateMatch(exact, "duplicate")
    if not account_id:
        return None
    probable = find_overlapping_source_duplicate(db, household_id, account_id, raw)
    if probable is not None:
        return DuplicateMatch(probable, "probable")
    return None


def is_hand_edited(db: Session, txn: Transaction) -> bool:
    """True when the household owns this row's shape, so imports must not touch it."""
    if txn.category_source == "user":
        return True
    split = db.scalar(
        select(TransactionSplit.id).where(TransactionSplit.transaction_id == txn.id).limit(1)
    )
    return split is not None


def get_or_create_merchant(db: Session, household_id, name: str) -> Merchant | None:
    """Resolve a payee to a merchant row, creating one if needed."""
    # Both columns are varchar(200); an over-long description (a bad import, a
    # statement footer absorbed into a row) must not abort the whole commit.
    normalized = normalize_text(name)[:200].strip()
    if not normalized:
        return None
    existing = db.scalar(
        select(Merchant).where(
            Merchant.household_id == household_id,
            Merchant.normalized_name == normalized,
        )
    )
    if existing:
        return existing
    merchant = Merchant(
        household_id=household_id,
        name=name.strip()[:200],
        normalized_name=normalized,
    )
    db.add(merchant)
    db.flush()
    return merchant


def suggest_category(
    db: Session, household_id, merchant_id, payee: str | None, description: str | None
) -> Category | None:
    """Auto-categorization: merchant default first, then pattern rules by priority."""
    category, _source = suggest_category_with_source(
        db, household_id, merchant_id, payee, description
    )
    return category


def suggest_category_with_source(
    db: Session,
    household_id,
    merchant_id,
    payee: str | None,
    description: str | None,
    category_hint: str | None = None,
) -> tuple[Category | None, str]:
    """Category plus how it was chosen ("merchant" / "rule" / "import" / "none").

    The bank's own category is the last resort: a merchant default or a rule the
    user wrote knows more than PNC's coarse label does.
    """
    from app.services.rules import resolve_category

    category, source = resolve_category(
        db, household_id, merchant_id=merchant_id, payee=payee, description=description
    )
    if category is None and category_hint:
        hinted = hinted_category(db, household_id, category_hint)
        if hinted is not None:
            return hinted, "import"
    return category, source


def commit_raw_transactions(
    db: Session,
    *,
    household_id,
    user: User,
    source_type: str,
    file_name: str | None,
    account_id: str,
    institution_id: str | None = None,
    items: list[tuple[RawTransaction | None, str | None]],
    mapping_config: dict | None = None,
) -> ImportBatch:
    """Canonical idempotent commit for provider-neutral raw transactions.

    Shared by CSV imports and connector syncs (SimpleFIN today, Plaid/OFX
    later). Duplicates are detected by external transaction ID, then by the
    stable dedupe hash, and are recorded — never re-inserted.

    `items` is a list of (raw_transaction_or_None, parse_error_or_None,
    optional_raw_row_dict). The optional third element preserves the source
    row for audit when parsing failed.
    """
    batch = ImportBatch(
        household_id=household_id,
        source_type=source_type,
        file_name=file_name,
        institution_id=uuid.UUID(institution_id) if institution_id else None,
        account_id=uuid.UUID(account_id) if account_id else None,
        status="processing",
        mapping_config=mapping_config,
        rows_total=len(items),
        created_by_id=user.id,
    )
    db.add(batch)
    db.flush()

    oldest_posted, duplicates_categorised = _process_items(
        db, batch, items, household_id=household_id, account_id=account_id
    )
    _finish_batch(db, batch, oldest_posted, duplicates_categorised, account_id)
    return batch


def commit_csv_session(
    db: Session,
    *,
    household_id,
    user: User,
    session,
    config: CsvMappingConfig,
) -> ImportBatch:
    """Commit a server-stored CSV session in 1,000-row chunks, one batch.

    The file is re-read from disk rather than trusting a browser-supplied row
    array, so the row count in the batch is the file's own count and the whole
    import is one transaction: a failure at row 4,000 leaves nothing behind.
    """
    from app.services.import_sessions import HARD_ROW_LIMIT, read_rows

    if session.total_rows > HARD_ROW_LIMIT:
        raise ValueError(
            f"Import has {session.total_rows:,} rows; the limit is {HARD_ROW_LIMIT:,}. "
            "Nothing was written."
        )
    batch = ImportBatch(
        household_id=household_id,
        source_type="csv",
        file_name=session.file_name,
        account_id=uuid.UUID(config.account_id) if config.account_id else None,
        status="processing",
        mapping_config=_mapping_payload(config),
        rows_total=session.total_rows,
        created_by_id=user.id,
    )
    db.add(batch)
    db.flush()

    oldest_posted: date | None = None
    duplicates_categorised = 0
    processed = 0
    for chunk in read_rows(session):
        items = [
            (*parse_row_to_raw(row, config, processed + j + 1 + config.skip_rows), row)
            for j, row in enumerate(chunk)
        ]
        chunk_oldest, chunk_duplicates = _process_items(
            db,
            batch,
            items,
            household_id=household_id,
            account_id=config.account_id or "",
            start_index=processed,
        )
        if chunk_oldest is not None and (
            oldest_posted is None or chunk_oldest < oldest_posted
        ):
            oldest_posted = chunk_oldest
        duplicates_categorised += chunk_duplicates
        processed += len(chunk)
        # Bound memory and keep the unit-of-work from growing without limit;
        # the commit itself stays at the end, so the import is all-or-nothing.
        db.flush()

    if processed != session.total_rows:
        raise ValueError(
            "The stored file changed while it was being imported "
            f"({processed:,} rows read, {session.total_rows:,} expected). Nothing was written."
        )
    _finish_batch(db, batch, oldest_posted, duplicates_categorised, config.account_id or "")
    return batch


def _mapping_payload(config: CsvMappingConfig) -> dict:
    return {
        "columns": config.columns,
        "date_format": config.date_format,
        "amount_mode": config.amount_mode,
        "debit_negative": config.debit_negative,
        "skip_rows": config.skip_rows,
        "invert_amounts": config.invert_amounts,
    }


def _process_items(
    db: Session,
    batch: ImportBatch,
    items: list,
    *,
    household_id,
    account_id: str,
    start_index: int = 0,
) -> tuple[date | None, int]:
    """Apply one chunk of parsed rows to `batch`; returns (oldest date, hint fills)."""
    oldest_posted: date | None = None
    duplicates_categorised = 0
    for offset, item in enumerate(items):
        i = start_index + offset
        raw, error = item[0], item[1]
        fallback_raw = item[2] if len(item) == 3 else None
        record = ImportRecord(
            batch_id=batch.id,
            row_number=i + 1,
            raw_data=raw.raw if raw else (fallback_raw or {}),
            status="error" if error else "skipped",
            external_id=raw.external_id if raw else None,
            error_message=error,
        )
        db.add(record)
        if error or raw is None:
            batch.rows_error += 1
            continue

        if not account_id:
            record.status = "error"
            record.error_message = "No target account assigned"
            batch.rows_error += 1
            continue

        dedupe_hash = build_dedupe_hash(
            account_id=account_id,
            posted_date=raw.posted_date or date(1970, 1, 1),
            amount=raw.amount or 0,
            payee=raw.payee,
            description=raw.description,
        )
        record.dedupe_hash = dedupe_hash

        existing = find_duplicate(db, household_id, account_id, raw, dedupe_hash=dedupe_hash)
        if existing is not None:
            matched = existing.transaction
            record.status = existing.kind
            record.matched_transaction_id = matched.id
            batch.rows_duplicate += 1
            if existing.kind == "probable":
                batch.rows_probable += 1
            # The same charge comes back once the bank settles it: the bridge
            # wrote it as pending, the statement says posted. Without this the
            # row keeps status="pending" and stays out of every analytic.
            # Only an exact identity (external id) may rewrite the amount or
            # date; the text heuristic must never move money around.
            same_source = bool(raw.external_id) and matched.source_transaction_id == raw.external_id
            changed: list[str] = []
            if not is_hand_edited(db, matched):
                if matched.status == "pending" and not raw.is_pending:
                    matched.status = "posted"
                    changed.append("status")
                if same_source and raw.posted_date and matched.posted_date != raw.posted_date:
                    matched.posted_date = raw.posted_date
                    changed.append("posted_date")
                if same_source and raw.amount is not None:
                    amount = Decimal(str(raw.amount)).quantize(Decimal("0.01"))
                    if matched.amount != amount:
                        matched.amount = amount
                        changed.append("amount")
                        # The old hash described the old amount; keep exact
                        # re-imports matching this row.
                        matched.dedupe_hash = dedupe_hash
            if changed:
                record.status = "updated"
                batch.rows_updated += 1
            # A duplicate still carries the bank's own label, which is often
            # better than nothing: the connector's wording never matched a
            # merchant, so the row arrived uncategorised.
            if matched.category_id is None:
                hinted = hinted_category(db, household_id, raw.category_hint)
                if hinted is not None:
                    matched.category_id = hinted.id
                    matched.category_source = "import"
                    duplicates_categorised += 1
                    db.flush()
            continue

        # Bank CSVs frequently carry only a description; without a payee there
        # would be no merchant to manage, so fall back to the description text.
        merchant = get_or_create_merchant(db, household_id, raw.payee or raw.description or "")
        category, category_origin = suggest_category_with_source(
            db,
            household_id,
            merchant.id if merchant else None,
            raw.payee,
            raw.description,
            raw.category_hint,
        )

        txn = Transaction(
            household_id=household_id,
            account_id=account_id,
            posted_date=raw.posted_date,
            authorized_date=raw.authorized_date,
            amount=Decimal(str(raw.amount)),
            currency=raw.currency or "USD",
            merchant_id=merchant.id if merchant else None,
            payee=raw.payee[:255] if raw.payee else None,
            original_description=raw.description,
            normalized_description=normalize_text(raw.description or raw.payee or "") or None,
            category_id=category.id if category else None,
            category_source=("import" if category_origin == "import" else "system")
            if category
            else "none",
            is_transfer=is_hinted_transfer(raw.category_hint),
            status="pending" if raw.is_pending else "posted",
            source_transaction_id=raw.external_id,
            import_batch_id=batch.id,
            dedupe_hash=dedupe_hash,
        )
        db.add(txn)
        db.flush()
        record.status = "imported"
        record.matched_transaction_id = txn.id
        batch.rows_imported += 1
        if raw.posted_date is not None and (
            oldest_posted is None or raw.posted_date < oldest_posted
        ):
            oldest_posted = raw.posted_date

    return oldest_posted, duplicates_categorised


def _finish_batch(
    db: Session,
    batch: ImportBatch,
    oldest_posted: date | None,
    duplicates_categorised: int,
    account_id: str,
) -> None:
    """Close out a batch: counters, recognition, audit log, commit."""
    batch.status = "completed"
    batch.completed_at = datetime.now(UTC)
    if duplicates_categorised:
        log.info(
            "duplicate_rows_categorised",
            count=duplicates_categorised,
            account_id=account_id,
            batch_id=str(batch.id),
        )
    if batch.rows_imported:
        # Deposits and inter-account transfers need recognising as part of the
        # import, otherwise direct-deposit income stays uncategorised and card
        # payments look like income on the receiving account.
        account = None
        if account_id:
            account = db.scalar(
                select(FinancialAccount).where(
                    FinancialAccount.id == uuid.UUID(account_id),
                    FinancialAccount.household_id == batch.household_id,
                )
            )
        recognize_for_import(
            db,
            household_id=batch.household_id,
            account=account,
            oldest_imported=oldest_posted,
        )
    db.commit()
    log.info(
        "import_completed",
        batch_id=str(batch.id),
        source_type=batch.source_type,
        imported=batch.rows_imported,
        duplicates=batch.rows_duplicate,
        probable=batch.rows_probable,
        updated=batch.rows_updated,
        errors=batch.rows_error,
    )


def commit_csv_import(
    db: Session,
    *,
    household_id,
    user: User,
    file_name: str | None,
    config: CsvMappingConfig,
    rows: list[dict[str, str]],
) -> ImportBatch:
    """Commit a CSV import idempotently (thin wrapper over commit_raw_transactions)."""
    items = [
        (*parse_row_to_raw(row, config, i + 1 + config.skip_rows), row)
        for i, row in enumerate(rows)
    ]
    return commit_raw_transactions(
        db,
        household_id=household_id,
        user=user,
        source_type="csv",
        file_name=file_name,
        account_id=config.account_id or "",
        institution_id=config.institution_id,
        items=items,
        mapping_config={
            "columns": config.columns,
            "date_format": config.date_format,
            "amount_mode": config.amount_mode,
            "debit_negative": config.debit_negative,
            "skip_rows": config.skip_rows,
            "invert_amounts": config.invert_amounts,
        },
    )


def save_import_mapping(
    db: Session,
    *,
    household_id,
    user: User,
    name: str,
    config: CsvMappingConfig,
    mapping_id: str | None = None,
) -> ImportMapping:
    """Persist a reusable column mapping (upsert by id)."""
    payload = {
        "columns": config.columns,
        "date_format": config.date_format,
        "amount_mode": config.amount_mode,
        "debit_negative": config.debit_negative,
        "skip_rows": config.skip_rows,
        "invert_amounts": config.invert_amounts,
    }
    if mapping_id:
        mapping = db.get(ImportMapping, uuid.UUID(mapping_id))
        if mapping is None or mapping.household_id != household_id:
            raise ValueError("Mapping not found")
        mapping.name = name
        mapping.config = payload
    else:
        mapping = ImportMapping(
            household_id=household_id,
            name=name,
            institution_id=uuid.UUID(config.institution_id) if config.institution_id else None,
            account_id=uuid.UUID(config.account_id) if config.account_id else None,
            config=payload,
            created_by_id=user.id,
        )
        db.add(mapping)
    db.commit()
    return mapping


def delete_import_batch(db: Session, household_id, batch_id: str) -> None:
    """Remove an import batch and all transactions it created (rollback-style)."""
    batch = db.get(ImportBatch, uuid.UUID(batch_id))
    if batch is None or batch.household_id != household_id:
        raise ValueError("Batch not found")
    db.query(Transaction).filter(Transaction.import_batch_id == batch.id).delete()
    db.query(ImportRecord).filter(ImportRecord.batch_id == batch.id).delete()
    db.delete(batch)
    db.commit()
