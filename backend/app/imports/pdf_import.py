"""Statement (PDF) import — reads the account-activity table out of a card statement.

Why this exists: some issuers only let you download monthly statement PDFs (Chase
credit cards among them), and a PDF is not a table you can map columns from. The
parser below turns the statement's text layer into the same neutral rows the CSV
importer produces, so the rest of the pipeline — preview, dedupe, recognition,
categorisation — is unchanged.

Design notes, in order of how much they matter:

* **The statement's own totals arbitrate the sign.** Issuers disagree about
  whether a purchase is printed as ``45.00`` or payments as ``-1,234.56``; rather
  than hardcoding one convention, each section's printed total is compared with
  the sum of its parsed rows and the orientation that matches is used. Mismatches
  are reported, never silently accepted.
* **Sections decide meaning, not heuristics.** ``PAYMENTS AND OTHER CREDITS``
  becomes positive (money onto the card), everything else (purchases, balance
  transfers, cash advances, fees, interest) becomes negative, which is how
  Pecunia stores card activity.
* **Years come from the statement period.** Statements print ``MM/DD`` only, so
  each row is placed in the year where it falls inside a period the document
  declares — this also makes a merged multi-month PDF work.
* **Only text-layer PDFs.** A scanned statement yields no text and is rejected
  with an explanation instead of an empty import.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from app.imports.csv_import import RawTransaction, normalize_text
from app.logging_conf import get_logger

log = get_logger("pecunia.imports")

MAX_PAGES = 120
MIN_TEXT_CHARS = 40

#: Section headings, as printed, mapped to a canonical section key.
SECTION_HEADINGS: tuple[tuple[str, str], ...] = (
    ("payments and other credits", "payments"),
    ("payments & other credits", "payments"),
    ("payments credits", "payments"),
    ("payment and other credits", "payments"),
    ("payments and credits", "payments"),
    ("balance transfers", "balance_transfer"),
    ("balance transfer", "balance_transfer"),
    ("cash advances", "cash_advance"),
    ("cash advance", "cash_advance"),
    ("fees charged", "fees"),
    ("interest charged", "interest"),
    ("new purchases", "purchase"),
    ("purchases", "purchase"),
    ("purchase", "purchase"),
)

#: Which sign a section's rows must carry once normalised (money onto the card
#: is positive; charges against it are negative).
SECTION_SIGN: dict[str, int] = {
    "payments": 1,
    "purchase": -1,
    "balance_transfer": -1,
    "cash_advance": -1,
    "fees": -1,
    "interest": -1,
}

#: Printed summary lines ("Total purchases 2,345.67") used to verify each section.
TOTAL_LABELS: tuple[tuple[str, str], ...] = (
    ("total payments and credits", "payments"),
    ("total payments & other credits", "payments"),
    ("total purchases", "purchase"),
    ("total new purchases", "purchase"),
    ("total balance transfers", "balance_transfer"),
    ("total cash advances", "cash_advance"),
    ("total fees charged", "fees"),
    ("total interest charged", "interest"),
)

#: Lines that look like transactions in other contexts and must never be rows.
NOISE_PATTERNS = (
    re.compile(r"^page \d+( of \d+)?$", re.I),
    re.compile(r"^continued on (the )?next page", re.I),
    re.compile(r"^date of\s+transaction", re.I),
    re.compile(r"^(previous|new|beginning|ending)\s+balance", re.I),
    re.compile(r"^(minimum|amount) payment due", re.I),
    re.compile(r"^payment due date", re.I),
    re.compile(r"^credit limit", re.I),
    re.compile(r"^available credit", re.I),
    re.compile(r"^account (number|summary|activity)", re.I),
    re.compile(r"^(opening|closing)\s*/\s*closing date", re.I),
    re.compile(r"^interest charge on", re.I),
    re.compile(r"^annual percentage rate", re.I),
    re.compile(r"^year-to-date", re.I),
)

DATE_TOKEN = r"\d{1,2}/\d{1,2}(?:/\d{2,4})?"
ROW_RE = re.compile(rf"^(?P<mdy>{DATE_TOKEN})(?:\s+{DATE_TOKEN})?\s+(?P<body>\S.*)$")
AMOUNT_TAIL_RE = re.compile(r"(?<![\d.,$])(?P<amount>\(?-?(?:\$)?\d+(?:,\d{3})*\.\d{2}\)?-?)\s*$")
PERIOD_RE = re.compile(rf"(?P<start>{DATE_TOKEN})\s*(?:-|–|—|to|through)\s*(?P<end>{DATE_TOKEN})")
LAST4_RE = re.compile(
    r"(?:ending in|account number[:\s]*|xxxx\s*)+[\dx*]*?(?P<last4>\d{4})\b", re.I
)
TOTAL_LINE_RE = re.compile(
    r"^(?P<label>[A-Za-z][A-Za-z &/'\-]*?)\s+(?P<amount>\(?-?(?:\$)?\d+(?:,\d{3})*\.\d{2}\)?)\s*$"
)


@dataclass
class StatementRow:
    posted_date: date
    description: str
    amount: Decimal
    section: str
    page: int

    def to_raw(self, *, bank: str | None, last4: str | None) -> RawTransaction:
        external = ":".join(
            [
                "statement",
                bank or "unknown",
                last4 or "unknown",
                self.posted_date.isoformat(),
                normalize_text(self.description),
                f"{self.amount:.2f}",
            ]
        )
        return RawTransaction(
            external_id=external,
            posted_date=self.posted_date,
            amount=self.amount,
            description=self.description,
            raw={
                "statement_section": self.section,
                "page": self.page,
                "bank": bank,
                "account_last4": last4,
            },
        )


@dataclass
class TotalCheck:
    label: str
    section: str
    printed: Decimal
    parsed: Decimal
    ok: bool

    def summary(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "printed": f"{self.printed:.2f}",
            "parsed": f"{self.parsed:.2f}",
            "ok": self.ok,
        }


@dataclass
class StatementParseResult:
    bank: str | None = None
    account_last4: str | None = None
    periods: list[tuple[date, date]] = field(default_factory=list)
    rows: list[StatementRow] = field(default_factory=list)
    checks: list[TotalCheck] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    pages: int = 0

    @property
    def period_start(self) -> date | None:
        return self.periods[0][0] if self.periods else None

    @property
    def period_end(self) -> date | None:
        return self.periods[-1][1] if self.periods else None

    @property
    def total_charges(self) -> Decimal:
        return sum((-r.amount for r in self.rows if r.amount < 0), Decimal("0"))

    @property
    def total_payments(self) -> Decimal:
        return sum((r.amount for r in self.rows if r.amount > 0), Decimal("0"))

    def summary(self) -> dict[str, Any]:
        return {
            "bank": self.bank,
            "account_last4": self.account_last4,
            "period_start": self.period_start.isoformat() if self.period_start else None,
            "period_end": self.period_end.isoformat() if self.period_end else None,
            "pages": self.pages,
            "row_count": len(self.rows),
            "total_charges": f"{self.total_charges:.2f}",
            "total_payments": f"{self.total_payments:.2f}",
            "checks": [c.summary() for c in self.checks],
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# Text extraction
# ---------------------------------------------------------------------------


def pdf_pages(content: bytes) -> list[list[str]]:
    """Return the text lines of every page. Raises ValueError for image-only PDFs."""
    try:
        import pdfplumber  # imported lazily: only PDF imports need it
    except ImportError as exc:  # pragma: no cover - deployment guard
        raise ValueError("PDF support is not installed on this server") from exc

    pages: list[list[str]] = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page in pdf.pages[:MAX_PAGES]:
            text = page.extract_text(x_tolerance=1.5, y_tolerance=3) or ""
            pages.append([line.rstrip() for line in text.splitlines() if line.strip()])
    joined = "\n".join("\n".join(p) for p in pages)
    if len(joined.strip()) < MIN_TEXT_CHARS:
        raise ValueError(
            "No text found in this PDF — it is a scan. Pecunia can only read statements "
            "whose text can be selected (Chase, Amex, Citi and Capital One all publish those)."
        )
    return pages


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def detect_bank(text: str) -> str | None:
    lowered = text.lower()
    for needle, name in (
        ("chase", "chase"),
        ("american express", "amex"),
        ("citi", "citi"),
        ("capital one", "capital_one"),
        ("discover", "discover"),
        ("bank of america", "bank_of_america"),
        ("wells fargo", "wells_fargo"),
    ):
        if needle in lowered:
            return name
    return None


def _parse_mdy(
    text: str, *, years: Iterable[int] | None, periods: list[tuple[date, date]]
) -> date | None:
    bits = text.split("/")
    try:
        month, day = int(bits[0]), int(bits[1])
    except (ValueError, IndexError):
        return None
    if len(bits) == 3 and bits[2]:
        raw_year = int(bits[2])
        year = raw_year + 2000 if raw_year < 100 else raw_year
        try:
            return date(year, month, day)
        except ValueError:
            return None
    if not periods:
        return None

    # Place the row in the year where it fits inside a declared statement period,
    # allowing three days of slack for a closing-date edge.
    def _fit(slack_days: int) -> list[date]:
        found: list[date] = []
        for _, end in periods:
            for year in (end.year, end.year - 1, end.year + 1):
                try:
                    candidate = date(year, month, day)
                except ValueError:
                    continue
                grace = timedelta(days=slack_days)
                if any(start - grace <= candidate <= stop + grace for start, stop in periods):
                    found.append(candidate)
        return found

    candidates = _fit(0) or _fit(3)
    if not candidates:
        try:
            return date(periods[-1][1].year, month, day)
        except ValueError:
            return None
    return min(candidates, key=lambda d: abs((d - periods[-1][1]).days))


def _decimal(raw: str) -> Decimal | None:
    text = raw.replace("$", "").replace(",", "").replace("\u2212", "-").strip()
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.endswith("-"):
        negative, text = True, text[:-1]
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return -abs(value) if negative else value


def find_periods(lines: list[str]) -> list[tuple[date, date]]:
    periods: list[tuple[date, date]] = []
    for line in lines:
        for match in PERIOD_RE.finditer(line):
            start = _parse_mdy(match.group("start"), years=None, periods=[])
            end_raw = match.group("end")
            end_full = _parse_mdy(end_raw, years=None, periods=[])
            if end_full is None:
                continue
            if start is None:
                # "08/28 - 09/25/26": the start shares the end's year, minus rollover.
                bits = match.group("start").split("/")
                year = end_full.year
                if int(bits[0]) > end_full.month:
                    year -= 1
                try:
                    start = date(year, int(bits[0]), int(bits[1]))
                except (ValueError, IndexError):
                    continue
            if (start, end_full) not in periods and start <= end_full:
                periods.append((start, end_full))
    periods.sort()
    return periods


#: A wrapped description tail is short, and in card statements it is upper case
#: ("ELECTRONIC WITHDRAWAL"). Anything longer, mixed case, or carrying an amount
#: is statement boilerplate rather than a merchant.
CONTINUATION_MIN = 3
CONTINUATION_MAX = 48
MAX_CONTINUATIONS = 2
MAX_DESCRIPTION = 120


def _is_noise(line: str) -> bool:
    return any(pattern.match(line) for pattern in NOISE_PATTERNS)


def _is_detail_line(line: str) -> bool:
    """True for a wrapped tail of the row above, False for page boilerplate.

    Statements put their footers directly under the last row of a page
    ("2026 Totals Year-to-Date", "Total fees charged in 2026 $0.00", or Chase's
    doubled-letter notice "yyoouu mmaayy hhaavvee rreecceeiivveedd ...") and those
    lines used to be appended to that row's merchant name.
    """
    text = line.strip()
    if not CONTINUATION_MIN <= len(text) <= CONTINUATION_MAX:
        return False
    if any(character.islower() for character in text):
        return False
    if not re.search(r"[A-Z]", text):
        return False
    if "$" in text or "%" in text:
        return False
    if re.search(r"\b(?:19|20)\d{2}\b", text):
        return False
    # An amount the row regex did not claim means this is not a description tail.
    return not re.search(r"\d+[.,]\d{2}\b", text)


def _heading_for(line: str) -> str | None:
    lowered = " ".join(line.lower().split())
    for heading, section in SECTION_HEADINGS:
        if lowered == heading or lowered.startswith(heading):
            return section
    return None


def _join_description(description: str, tail: str) -> str:
    joined = f"{description} {tail}".strip()
    return joined[:MAX_DESCRIPTION].strip()


def _repeated_rows(rows: list[StatementRow]) -> int:
    """How many rows share a key with an earlier row of the same statement.

    Statements legitimately carry equal charges on the same day; the importer's
    duplicate protection cannot tell them apart from a re-import, so the count is
    surfaced rather than silently dropped.
    """
    seen: set[tuple[date, str, Decimal]] = set()
    repeated = 0
    for row in rows:
        key = (row.posted_date, normalize_text(row.description), row.amount)
        if key in seen:
            repeated += 1
        else:
            seen.add(key)
    return repeated


def _total_for(line: str) -> tuple[str, str, Decimal] | None:
    match = TOTAL_LINE_RE.match(line)
    if not match:
        return None
    label = " ".join(match.group("label").lower().split())
    if any(character.isdigit() for character in label):
        # "Total fees charged in 2026 0.00" is a year-to-date footer, not a total
        # for the statement period.
        return None
    for prefix, section in TOTAL_LABELS:
        if label.startswith(prefix):
            amount = _decimal(match.group("amount"))
            if amount is None:
                return None
            return prefix.title(), section, abs(amount)
    return None


def parse_statement_pages(pages: list[list[str]]) -> StatementParseResult:
    result = StatementParseResult(pages=len(pages))
    lines = [line for page in pages for line in page]
    document = "\n".join(lines)
    result.bank = detect_bank(document)
    last4 = LAST4_RE.search(document)
    if last4:
        result.account_last4 = last4.group("last4")
    result.periods = find_periods(lines)
    if not result.periods:
        result.warnings.append(
            "No statement period found (expected something like 08/28/26 - 09/25/26); "
            "dates without a year cannot be placed and rows may be skipped."
        )

    printed_totals: list[tuple[str, str, Decimal]] = []
    section: str | None = None
    pending: StatementRow | None = None
    continuations = 0

    for page_index, page in enumerate(pages, start=1):
        for line in page:
            stripped = line.strip()
            if not stripped:
                continue

            total = _total_for(stripped)
            if total is not None:
                printed_totals.append(total)
                pending = None
                continue

            heading = _heading_for(stripped)
            if heading is not None:
                section = heading
                pending = None
                continue

            if _is_noise(stripped):
                pending = None
                continue

            match = ROW_RE.match(stripped)
            if match and section is not None:
                body = match.group("body")
                amount_match = AMOUNT_TAIL_RE.search(body)
                if amount_match is None:
                    # A dated line with no amount is a detail line for the row above
                    # ("ELECTRONIC WITHDRAWAL"); keep the words, drop the date.
                    tail = " ".join(body.strip(" .").split())
                    if (
                        pending is not None
                        and continuations < MAX_CONTINUATIONS
                        and _is_detail_line(tail)
                    ):
                        pending.description = _join_description(pending.description, tail)
                        continuations += 1
                    continue
                amount = _decimal(amount_match.group("amount"))
                description = body[: amount_match.start()].strip(" .")
                posted = _parse_mdy(match.group("mdy"), years=None, periods=result.periods)
                if amount is None or posted is None or not description:
                    pending = None
                    continue
                # A statement only carries rows inside its own cycle; anything
                # outside belongs to a different statement and stays out.
                if result.periods and not any(
                    start <= posted <= stop for start, stop in result.periods
                ):
                    pending = None
                    continue
                row = StatementRow(
                    posted_date=posted,
                    description=" ".join(description.split())[:MAX_DESCRIPTION],
                    amount=amount,
                    section=section,
                    page=page_index,
                )
                result.rows.append(row)
                pending = row
                continuations = 0
                continue

            # Continuation of the previous row's description ("ELECTRONIC WITHDRAWAL",
            # a city/state tail). Statement footers reach this branch too, so the
            # text has to look like a merchant detail to be kept.
            if (
                pending is not None
                and continuations < MAX_CONTINUATIONS
                and _is_detail_line(stripped)
            ):
                pending.description = _join_description(pending.description, stripped)
                continuations += 1

        # A description never continues onto the next page: statements repeat
        # their headers and footers there.
        pending = None
        continuations = 0

    _orient_and_check(result, printed_totals)
    repeated = _repeated_rows(result.rows)
    if repeated:
        result.warnings.append(
            f"{repeated} rows repeat an identical date, description and amount "
            "(for example two equal charges on the same day). Duplicate protection "
            "keeps one of each, so check those rows on the statement."
        )
    if not result.rows:
        result.warnings.append(
            "No transactions matched. The statement may use a layout Pecunia does not read yet."
        )
    return result


def _orient_and_check(
    result: StatementParseResult, printed_totals: list[tuple[str, str, Decimal]]
) -> None:
    """Turn printed amounts into Pecunia signs, using the statement's totals as arbiter."""
    by_section: dict[str, list[StatementRow]] = {}
    for row in result.rows:
        by_section.setdefault(row.section, []).append(row)

    totals_map: dict[str, tuple[str, Decimal]] = {}
    for label, section, amount in printed_totals:
        totals_map.setdefault(section, (label, amount))

    for section, rows in by_section.items():
        desired_sign = SECTION_SIGN.get(section, -1)
        printed = totals_map.get(section)
        flip = True  # default: cards print charges positive, payments negative
        if printed is not None:
            target = desired_sign * printed[1]
            as_is = sum((r.amount for r in rows), Decimal("0"))
            flipped = sum((-r.amount for r in rows), Decimal("0"))
            flip = abs(flipped - target) <= abs(as_is - target)
        if flip:
            for row in rows:
                row.amount = -row.amount

    for section, (label, printed_total) in totals_map.items():
        rows = by_section.get(section, [])
        parsed = sum((r.amount for r in rows), Decimal("0"))
        target = SECTION_SIGN.get(section, -1) * printed_total
        result.checks.append(
            TotalCheck(
                label=label,
                section=section,
                printed=printed_total,
                parsed=parsed if SECTION_SIGN.get(section, -1) > 0 else -parsed,
                ok=abs(parsed - target) <= Decimal("0.02"),
            )
        )

    for check in result.checks:
        if not check.ok:
            result.warnings.append(
                f"{check.label} does not match the parsed rows "
                f"(statement {check.printed:.2f}, parsed {check.parsed:.2f}) — "
                "check the preview for missing or extra lines before committing."
            )
    unmatched = [label for label, section, _ in printed_totals if section != "payments"]
    if result.rows and not any(r.section == "payments" for r in result.rows) and unmatched:
        result.warnings.append("No payments section was found; only card charges were parsed.")


def parse_statement_bytes(content: bytes) -> StatementParseResult:
    if not content:
        raise ValueError("The uploaded file is empty")
    result = parse_statement_pages(pdf_pages(content))
    log.info(
        "statement_parsed",
        bank=result.bank,
        last4=result.account_last4,
        pages=result.pages,
        rows=len(result.rows),
        period_start=result.period_start.isoformat() if result.period_start else None,
        period_end=result.period_end.isoformat() if result.period_end else None,
        checks_ok=sum(1 for c in result.checks if c.ok),
        checks_total=len(result.checks),
    )
    return result


# ---------------------------------------------------------------------------
# Bridge to the CSV wizard's row shape
# ---------------------------------------------------------------------------

STATEMENT_HEADERS = ["date", "description", "amount"]


def statement_to_rows(result: StatementParseResult) -> list[dict[str, str]]:
    rows = [
        {
            "date": row.posted_date.isoformat(),
            "description": row.description,
            "amount": f"{row.amount:.2f}",
        }
        for row in sorted(result.rows, key=lambda r: (r.posted_date, r.description))
    ]
    return rows


def statement_to_raw(result: StatementParseResult) -> list[RawTransaction]:
    return [
        row.to_raw(bank=result.bank, last4=result.account_last4)
        for row in sorted(result.rows, key=lambda r: (r.posted_date, r.description))
    ]
