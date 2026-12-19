"""Statement (PDF) import tests.

The fixtures are *text layers*: what pdfplumber hands the parser once the PDF has
been opened. Keeping the tests at that level makes the layout rules (sections,
years, sign orientation, total checks) testable without shipping a bank's
statement as a test asset. `test_pdf_bytes_round_trip` additionally builds a real
one-page PDF from those lines, so the pdfplumber path itself is exercised.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.imports.csv_import import normalize_text
from app.imports.pdf_import import (
    STATEMENT_HEADERS,
    parse_statement_bytes,
    parse_statement_pages,
    statement_to_raw,
    statement_to_rows,
)


def _tiny_pdf(lines: list[str]) -> bytes:
    """Build a minimal single-page PDF whose text layer is exactly `lines`."""
    escaped = [line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)") for line in lines]
    text = "BT /F1 9 Tf 40 740 Td 12 TL\n" + "".join(f"({line}) Tj T*\n" for line in escaped) + "ET"
    stream = text.encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


CHASE_PAGE_1 = [
    "CHASE FREEDOM UNLIMITED",
    "Account Activity",
    "Opening/Closing Date 08/28/26 - 09/25/26",
    "Account Number: XXXX XXXX XXXX 8902",
    "Date of",
    "Transaction Merchant Name or Transaction Description $ Amount",
    "PAYMENTS AND OTHER CREDITS",
    "09/16 Payment Thank You-Mobile -1,394.64",
    "Total payments and credits -1,394.64",
    "PURCHASE",
    "08/28 AMAZON MKTPLACE PMTS AMZN.COM/BILL WA 14.99",
    "08/29 WHOLEFDS MKT #10034 82.13",
    "08/31 ELECTRONIC WITHDRAWAL",
    "08/31 OATH ANIMAL HOSPITAL 1020.84",
    "09/02 AMAZON REFUND -24.43",
    "09/05 NEWREZ-SHELLPOINT MORTGAGE 3111.00",
    "Total purchases 4,204.53",
    "INTEREST CHARGED",
    "Total interest charged for this period 0.00",
    "Page 1 of 2",
]


def _result():
    return parse_statement_pages([CHASE_PAGE_1])


def test_period_account_and_bank_are_read() -> None:
    result = _result()
    assert result.bank == "chase"
    assert result.account_last4 == "8902"
    assert result.periods == [(date(2026, 8, 28), date(2026, 9, 25))]


def test_sections_decide_sign_not_the_printed_minus() -> None:
    result = _result()
    rows = {(r.posted_date, r.description.split()[0]): r for r in result.rows}
    payment = rows[(date(2026, 9, 16), "Payment")]
    assert payment.amount == Decimal("1394.64")  # money onto the card
    assert payment.section == "payments"
    purchase = rows[(date(2026, 8, 28), "AMAZON")]
    assert purchase.amount == Decimal("-14.99")  # charge against the card
    refund = rows[(date(2026, 9, 2), "AMAZON")]
    assert refund.amount == Decimal("24.43")  # refund flips to a credit


def test_wrapped_description_lines_are_folded_into_the_row() -> None:
    result = _result()
    whole = next(r for r in result.rows if "WHOLEFDS" in r.description)
    # A detail line printed under a row joins that row, without repeating its date.
    assert whole.description == "WHOLEFDS MKT #10034 ELECTRONIC WITHDRAWAL"
    oath = next(r for r in result.rows if "OATH ANIMAL" in r.description)
    assert oath.description == "OATH ANIMAL HOSPITAL"
    assert oath.amount == Decimal("-1020.84")


def test_header_and_footer_lines_never_become_transactions() -> None:
    descriptions = [r.description for r in _result().rows]
    assert not any("Page 1" in d for d in descriptions)
    assert not any("Opening/Closing" in d for d in descriptions)
    assert len(descriptions) == 6


def test_statement_totals_verify_the_parsed_rows() -> None:
    result = _result()
    checks = {c.section: c for c in result.checks}
    assert checks["purchase"].printed == Decimal("4204.53")
    assert checks["purchase"].ok, checks["purchase"].summary()
    assert checks["payments"].ok
    assert result.warnings == []


def test_a_mismatched_total_is_reported_not_hidden() -> None:
    lines = [
        line.replace("Total purchases 4,204.53", "Total purchases 9,999.99")
        for line in CHASE_PAGE_1
    ]
    result = parse_statement_pages([lines])
    purchase = next(c for c in result.checks if c.section == "purchase")
    assert purchase.ok is False
    assert any("does not match the parsed rows" in w for w in result.warnings)


def test_december_statement_places_january_rows_in_the_new_year() -> None:
    lines = [
        "CHASE SAPPHIRE PREFERRED",
        "Opening/Closing Date 12/01/25 - 12/31/25",
        "PURCHASE",
        "12/28 AMAZON MKTPLACE 20.00",
        "01/02 WHOLEFDS MKT 45.00",
    ]
    rows = {r.posted_date: r for r in parse_statement_pages([lines]).rows}
    assert date(2025, 12, 28) in rows
    # 01/02 has no year printed; it belongs to the following year, outside this
    # statement period, so it is not claimed by this statement.
    assert date(2026, 1, 2) not in rows


def test_merged_statements_resolve_each_periods_year() -> None:
    page_one = [
        "CHASE SAPPHIRE PREFERRED",
        "Opening/Closing Date 11/01/25 - 11/30/25",
        "PURCHASE",
        "11/04 AMAZON MKTPLACE 20.00",
    ]
    page_two = [
        "CHASE SAPPHIRE PREFERRED",
        "Opening/Closing Date 01/01/26 - 01/31/26",
        "PURCHASE",
        "01/04 AMAZON MKTPLACE 30.00",
    ]
    result = parse_statement_pages([page_one, page_two])
    assert sorted(r.posted_date for r in result.rows) == [date(2025, 11, 4), date(2026, 1, 4)]


def test_rows_bridge_to_the_csv_wizard_shape() -> None:
    result = _result()
    rows = statement_to_rows(result)
    assert list(rows[0]) == STATEMENT_HEADERS
    assert rows[0]["date"] == "2026-08-28"
    assert rows[0]["amount"] == "-14.99"
    assert all(isinstance(value, str) for row in rows for value in row.values())


def test_raw_transactions_carry_a_stable_external_id() -> None:
    first = statement_to_raw(_result())
    second = statement_to_raw(_result())
    assert [r.external_id for r in first] == [r.external_id for r in second]
    assert first[0].external_id.startswith("statement:chase:8902:2026-08-28:")


def test_pdf_bytes_round_trip_through_pdfplumber() -> None:
    pdf = _tiny_pdf(CHASE_PAGE_1)
    result = parse_statement_bytes(pdf)
    assert result.pages == 1
    assert result.bank == "chase"
    assert len(result.rows) == 6
    assert result.periods == [(date(2026, 8, 28), date(2026, 9, 25))]


def test_scanned_pdf_is_rejected_with_an_explanation() -> None:
    with pytest.raises(ValueError, match="No text found in this PDF"):
        parse_statement_bytes(_tiny_pdf([""]))


# The footer Chase prints under the last row of every page, verbatim from a real
# statement (the doubled letters are how that text layer renders).
CHASE_PAGE_FOOTER = [
    "2026 Totals Year-to-Date",
    "Total fees charged in 2026 $0.00",
    "Total interest charged in 2026 $0.00",
    "yyoouu mmaayy hhaavvee rreecceeiivveedd iinntteerreesstt cchhaarrggeess",
    "ANNUAL BALANCE BALANCE TYPE PERCENTAGE SUBJECT TO INTEREST RATE APR INTEREST RATE CHARGES",
    "Purchases 26.24% (v) $1,754.28 $0.00",
]

CHASE_PAGE_WITH_FOOTER = [
    "CHASE FREEDOM UNLIMITED",
    "Opening/Closing Date 12/19/25 - 01/18/26",
    "Account Number: XXXX XXXX XXXX 8902",
    "PURCHASE",
    "12/19 COSTCO WHSE #0237 MELVILLE NY 227.75",
    "Page 1 of 6",
    *CHASE_PAGE_FOOTER,
]


def test_page_footer_is_never_folded_into_the_last_row() -> None:
    result = parse_statement_pages([CHASE_PAGE_WITH_FOOTER])
    assert [r.description for r in result.rows] == ["COSTCO WHSE #0237 MELVILLE NY"]


def test_year_to_date_footer_is_not_read_as_a_period_total() -> None:
    result = parse_statement_pages([CHASE_PAGE_WITH_FOOTER])
    labels = {check.label.lower() for check in result.checks}
    assert not any("fees" in label or "interest" in label for label in labels)


def test_boilerplate_footer_keeps_a_real_statement_importable() -> None:
    pages = [CHASE_PAGE_WITH_FOOTER, CHASE_PAGE_WITH_FOOTER, CHASE_PAGE_WITH_FOOTER]
    pages = [
        [line.replace("12/19", f"01/0{index + 1}") for line in page]
        for index, page in enumerate(pages)
    ]
    result = parse_statement_pages(pages)
    assert len(result.rows) == 3
    longest = max(len(r.description) for r in result.rows)
    assert longest <= 120
    # A merchant name of this size is what the database column accepts.
    assert max(len(normalize_text(r.description)) for r in result.rows) <= 200


def test_repeated_rows_are_reported_not_silently_collapsed() -> None:
    page = [
        "Opening/Closing Date 12/19/25 - 01/18/26",
        "PURCHASE",
        "12/20 STARBUCKS #123 5.00",
        "12/20 STARBUCKS #123 5.00",
        "12/20 COSTCO WHSE #0237 227.75",
        "Total purchases 237.75",
    ]
    result = parse_statement_pages([page])
    assert len(result.rows) == 3
    assert any("repeat an identical date" in warning for warning in result.warnings)
