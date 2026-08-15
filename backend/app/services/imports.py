"""Canonical import service: normalize, dedupe, persist.

This is the single write path from raw import data into the canonical
transaction store. All import sources (CSV today; Plaid/SimpleFIN/OFX
later) must go through here so deduplication and auditability stay in
one place.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from app.imports.csv_import import (
    CsvMappingConfig,
    RawTransaction,
    build_dedupe_hash,
    normalize_text,
    parse_row_to_raw,
)
from app.logging_conf import get_logger
from app.models.entities import User
from app.models.imports import ImportBatch, ImportMapping, ImportRecord
from app.models.transactions import CategorizationRule, Category, Merchant, Transaction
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


def get_or_create_merchant(db: Session, household_id, name: str) -> Merchant | None:
    """Resolve a payee to a merchant row, creating one if needed."""
    normalized = normalize_text(name)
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


def suggest_category(db: Session, household_id, merchant_id, payee: str | None, description: str | None) -> Category | None:
    """Auto-categorization: merchant default first, then pattern rules by priority."""
    if merchant_id:
        merchant = db.get(Merchant, merchant_id)
        if merchant and merchant.default_category_id:
            cat = db.get(Category, merchant.default_category_id)
            if cat:
                return cat
    haystack = normalize_text(f"{payee or ''} {description or ''}")
    if haystack:
        rules = db.scalars(
            select(CategorizationRule)
            .where(
                CategorizationRule.household_id == household_id,
                CategorizationRule.is_active.is_(True),
            )
            .order_by(CategorizationRule.priority, CategorizationRule.created_at)
        ).all()
        for rule in rules:
            pattern = normalize_text(rule.description_pattern or "")
            if pattern and pattern in haystack:
                cat = db.get(Category, rule.category_id)
                if cat:
                    return cat
    return None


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

    for i, item in enumerate(items):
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

        existing = find_existing_transaction(
            db, household_id, account_id, raw, dedupe_hash=dedupe_hash
        )
        if existing:
            record.status = "duplicate"
            record.matched_transaction_id = existing.id
            batch.rows_duplicate += 1
            continue

        merchant = (
            get_or_create_merchant(db, household_id, raw.payee) if raw.payee else None
        )
        category = suggest_category(
            db, household_id, merchant.id if merchant else None, raw.payee, raw.description
        )

        txn = Transaction(
            household_id=household_id,
            account_id=account_id,
            posted_date=raw.posted_date,
            authorized_date=raw.authorized_date,
            amount=Decimal(str(raw.amount)),
            currency=raw.currency or "USD",
            merchant_id=merchant.id if merchant else None,
            payee=raw.payee,
            original_description=raw.description,
            normalized_description=normalize_text(raw.description or raw.payee or "") or None,
            category_id=category.id if category else None,
            category_source="system" if category else "none",
            is_transfer=False,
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

    batch.status = "completed"
    batch.completed_at = datetime.now(UTC)
    db.commit()
    log.info(
        "import_completed",
        batch_id=str(batch.id),
        source_type=source_type,
        imported=batch.rows_imported,
        duplicates=batch.rows_duplicate,
        errors=batch.rows_error,
    )
    return batch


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
