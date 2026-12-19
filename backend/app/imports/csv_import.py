"""Import layer — provider abstraction and the CSV implementation.

Design for future connectors (Plaid, SimpleFIN, OFX/QFX, broker CSV):

    class ProviderProtocol(Protocol):
        name: str
        def fetch_transactions(self, institution, since: date) -> list[RawTransaction]
        def fetch_balances(self, institution) -> list[RawBalance]

A provider converts source data into `RawTransaction` / `RawBalance`
dataclasses, which the canonical import service (`services.imports`) then
normalizes, dedupes, and persists. Providers never write to the database
directly. See docs/architecture.md.

The CSV path is implemented fully; other providers are mockable stubs so
no real bank credentials ever appear in this MVP.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Protocol

from app.logging_conf import get_logger

log = get_logger("pecunia.imports")

FIELD_OPTIONS = {
    "date": ["date", "posted_date", "posting date", "transaction date", "trans date"],
    "authorized_date": ["authorized_date", "auth date"],
    "description": ["description", "desc", "memo", "name", "payee", "merchant", "details", "narrative"],
    "payee": ["payee", "merchant", "counterparty"],
    "amount": ["amount", "value", "total"],
    "debit": ["debit", "withdrawal", "debits", "withdrawals"],
    "credit": ["credit", "deposit", "credits", "deposits"],
    "category": ["category", "cat"],
    "external_id": ["transaction id", "txn id", "reference", "fitid", "id"],
    "currency": ["currency", "cur"],
}

REQUIRED_FIELDS: dict[str, list[str]] = {
    "signed": ["date", "amount"],
    "debit_credit": ["date", "debit", "credit"],
}

DATE_FORMATS = {
    "auto": None,
    "ymd": "%Y-%m-%d",
    "mdy": "%m/%d/%Y",
    "dmy": "%d/%m/%Y",
    "ymd_dot": "%Y.%m.%d",
    "mdy_compact": "%m%d%Y",
}


@dataclass
class RawTransaction:
    """Canonical provider-neutral transaction shape."""
    external_id: str | None = None
    posted_date: date | None = None
    authorized_date: date | None = None
    amount: Decimal | None = None  # signed: negative = expense
    currency: str = "USD"
    payee: str | None = None
    description: str | None = None
    category_hint: str | None = None
    is_pending: bool = False
    # Identifier of the account at the source provider (used for routing).
    source_account_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class RawBalance:
    external_id: str | None = None
    as_of_date: date | None = None
    balance: Decimal | None = None
    currency: str = "USD"
    raw: dict[str, Any] = field(default_factory=dict)


class ProviderProtocol(Protocol):
    name: str

    def fetch_transactions(self, institution, since: date) -> list[RawTransaction]: ...
    def fetch_balances(self, institution) -> list[RawBalance]: ...


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------

def normalize_text(value: Any) -> str:
    """Lowercase, collapse whitespace, strip punctuation noise for matching."""
    if value is None:
        return ""
    text = str(value).lower()
    text = re.sub(r"[^a-z0-9\s]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def build_dedupe_hash(
    *,
    account_id: uuid.UUID | str,
    posted_date: date | str,
    amount: Decimal | float | str,
    payee: str | None = None,
    description: str | None = None,
) -> str:
    """Stable SHA-256 hash over (account, date, amount, payee, description).

    Amount is normalized to two decimals so 12.4 and 12.40 collide.
    """
    key = "|".join(
        [
            str(account_id),
            str(posted_date),
            f"{Decimal(str(amount)).quantize(Decimal('0.01')):.2f}",
            normalize_text(payee),
            normalize_text(description),
        ]
    )
    return hashlib.sha256(key.encode()).hexdigest()


# ---------------------------------------------------------------------------
# CSV parsing
# ---------------------------------------------------------------------------

@dataclass
class CsvParseResult:
    headers: list[str]
    rows: list[dict[str, str]]
    delimiter: str
    total_rows: int
    truncated: bool = False


def sniff_delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def parse_csv_bytes(content: bytes, max_preview_rows: int = 500) -> CsvParseResult:
    """Parse CSV content robustly. First pass for headers + preview rows."""
    text = _decode(content)
    delimiter = sniff_delimiter(text[:4096])
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = [h.strip() for h in (reader.fieldnames or [])]
    rows: list[dict[str, str]] = []
    for row in reader:
        rows.append({k.strip(): (v or "") for k, v in row.items()})
        if len(rows) >= max_preview_rows:
            break
    total = len(rows)
    # Count remaining rows for an accurate total.
    for _ in reader:
        total += 1
    return CsvParseResult(
        headers=headers, rows=rows, delimiter=delimiter, total_rows=total,
        truncated=total > max_preview_rows,
    )


def _decode(content: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1", errors="replace")


def _parse_amount(value: str) -> Decimal | None:
    """Parse a money cell from any of the shapes banks actually export.

    Handles sign-before-currency (PNC: "- $480"), no-decimals whole amounts,
    thousands separators, parentheses negatives, unicode minus, trailing CR/DR,
    and a trailing minus sign ("480.00-").
    """
    v = (value or "").strip()
    if not v:
        return None
    v = (
        v.replace("\u2212", "-")
        .replace("\u00a0", " ")
        .replace("\u2007", " ")
        .replace("$", "")
        .replace(",", "")
        .replace(" ", "")
        .strip()
    )
    if v in {"", "-", "--", "+", "."}:
        return None

    negative = False
    # Parentheses notation: (123.45) = -123.45
    if v.startswith("(") and v.endswith(")"):
        negative = True
        v = v[1:-1].strip()
    # Bank suffixes: 45.00 DR is an outflow, 45.00 CR an inflow.
    upper = v.upper()
    if upper.endswith("DR"):
        negative = True
        v = v[:-2].strip()
    elif upper.endswith("CR"):
        v = v[:-2].strip()
    # Trailing minus: 480.00-
    if v.endswith("-"):
        negative = True
        v = v[:-1].strip()
    if v in {"", "-"}:
        return None
    try:
        d = Decimal(v)
    except Exception:
        return None
    return -abs(d) if negative else d


def _parse_date(value: str, fmt: str | None) -> date | None:
    v = value.strip().strip("'\"")
    if not v:
        return None
    # Some exports append a time ("01/15/2026 00:00:00", ISO with a T).
    for separator in ("T", " "):
        if separator in v:
            head = v.split(separator, 1)[0].strip()
            if head:
                v = head
            break
    if fmt:
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            return None
    # Auto: try common formats.
    for f in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%Y.%m.%d", "%m%d%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v, f).date()
        except ValueError:
            continue
    return None


def guess_field_mapping(headers: list[str]) -> dict[str, str | None]:
    """Heuristic initial mapping from column names to canonical fields."""
    mapping: dict[str, str | None] = {
        "date": None, "authorized_date": None, "description": None, "payee": None,
        "amount": None, "debit": None, "credit": None, "category": None,
        "external_id": None, "currency": None,
    }
    for header in headers:
        h = header.lower().strip()
        for canonical_name, options in FIELD_OPTIONS.items():
            if mapping[canonical_name] is None and any(opt in h or h in opt for opt in options):
                mapping[canonical_name] = header
                break
    return mapping
    return mapping


@dataclass
class CsvMappingConfig:
    """User-confirmed column mapping + parse options."""
    account_id: str | None = None
    institution_id: str | None = None
    columns: dict[str, str | None] = field(default_factory=dict)
    date_format: str = "auto"  # key into DATE_FORMATS
    amount_mode: str = "signed"  # signed | debit_credit
    debit_negative: bool = True
    skip_rows: int = 0
    invert_amounts: bool = False


def parse_row_to_raw(
    row: dict[str, str],
    config: CsvMappingConfig,
    row_number: int,
) -> tuple[RawTransaction | None, str | None]:
    """Map one CSV row to a RawTransaction. Returns (txn, error)."""
    cols = config.columns
    date_fmt = DATE_FORMATS.get(config.date_format)

    date_val = cols.get("date")
    posted = _parse_date(row.get(date_val or "", ""), date_fmt) if date_val else None
    if posted is None:
        return None, f"Row {row_number}: missing or unparseable date"

    auth_val = cols.get("authorized_date")
    authorized = (
        _parse_date(row.get(auth_val or "", ""), date_fmt) if auth_val else None
    )

    amount: Decimal | None = None
    if config.amount_mode == "debit_credit":
        debit_col = cols.get("debit")
        credit_col = cols.get("credit")
        debit = _parse_amount(row.get(debit_col or "", "")) if debit_col else None
        credit = _parse_amount(row.get(credit_col or "", "")) if credit_col else None
        if debit is not None and debit != 0:
            amount = -abs(debit) if config.debit_negative else abs(debit)
        elif credit is not None:
            amount = abs(credit)
    else:
        amount_col = cols.get("amount")
        amount = _parse_amount(row.get(amount_col or "", "")) if amount_col else None
    if amount is None:
        return None, f"Row {row_number}: missing or unparseable amount"
    if config.invert_amounts:
        amount = -amount

    desc_col = cols.get("description")
    payee_col = cols.get("payee")
    cat_col = cols.get("category")
    ext_col = cols.get("external_id")

    return RawTransaction(
        external_id=row.get(ext_col or "", "").strip() or None if ext_col else None,
        posted_date=posted,
        authorized_date=authorized,
        amount=amount,
        payee=(row.get(payee_col or "", "") or None) if payee_col else None,
        description=(row.get(desc_col or "", "") or None) if desc_col else None,
        category_hint=(row.get(cat_col or "", "") or None) if cat_col else None,
        raw={k: v for k, v in row.items()},
    ), None


def preview_rows(
    headers: list[str],
    rows: list[dict[str, str]],
    config: CsvMappingConfig,
    household_id,
    db,
) -> dict:
    """Parse preview rows with validation + duplicate flags."""
    from app.services.imports import find_duplicate  # deferred import

    parsed: list[dict] = []
    duplicate_count = 0
    probable_count = 0
    error_count = 0
    for i, row in enumerate(rows):
        txn, error = parse_row_to_raw(row, config, i + 1 + config.skip_rows)
        if error:
            parsed.append({
                "row_number": i + 1,
                "status": "error",
                "error": error,
                "raw": row,
            })
            error_count += 1
            continue
        assert txn is not None
        account_id = config.account_id or ""
        dedupe_hash = build_dedupe_hash(
            account_id=account_id or "unassigned",
            posted_date=txn.posted_date or date(1970, 1, 1),
            amount=txn.amount or 0,
            payee=txn.payee,
            description=txn.description,
        )
        status = "new"
        matched = None
        if account_id:
            match = find_duplicate(
                db, household_id, account_id, txn, dedupe_hash=dedupe_hash
            )
            if match is not None:
                matched = match.transaction
                status = match.kind
                duplicate_count += 1
                if match.kind == "probable":
                    probable_count += 1
        parsed.append({
            "row_number": i + 1,
            "status": status,
            "external_id": txn.external_id,
            "posted_date": txn.posted_date.isoformat() if txn.posted_date else None,
            "amount": str(txn.amount),
            "payee": txn.payee,
            "description": txn.description,
            "dedupe_hash": dedupe_hash,
            "matched_transaction_id": str(matched.id) if matched else None,
            "raw": row,
        })
    result = {
        "rows": parsed,
        "duplicate_count": duplicate_count,
        "probable_count": probable_count,
        "error_count": error_count,
        "new_count": len(parsed) - duplicate_count - error_count,
        "total_rows": len(rows),
    }
    if error_count:
        # The preview table shows per-row reasons, but a systematic parse
        # failure (a new bank dialect) must also be visible in the server log.
        reasons: dict[str, int] = {}
        for row in parsed:
            message = row.get("error")
            if message:
                reason = message.split(":", 1)[-1].strip()
                reasons[reason] = reasons.get(reason, 0) + 1
        log.warning(
            "import_preview_errors",
            error_count=error_count,
            total_rows=len(rows),
            reasons=reasons,
            headers=headers[:12],
        )
    return result
