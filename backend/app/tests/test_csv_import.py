"""CSV parsing, deduplication, and idempotent imports."""

import uuid
from datetime import date
from decimal import Decimal

from app.imports.csv_import import (
    CsvMappingConfig,
    build_dedupe_hash,
    guess_field_mapping,
    parse_csv_bytes,
    parse_row_to_raw,
    preview_rows,
    sniff_delimiter,
)
from app.models.transactions import Transaction
from app.tests.helpers import csrf_headers, register_bootstrap

SIGNED_CSV = """Date,Description,Amount
2026-01-05,SAFEWAY GROCERY,-87.43
2026-01-06,ACME PAYROLL,2600.00
2026-01-07,STARBUCKS,-5.75
"""

DEBIT_CREDIT_CSV = """Posted Date,Details,Debit,Credit
01/05/2026,SAFEWAY GROCERY,87.43,
01/06/2026,ACME PAYROLL,,2600.00
"""

DUPLICATE_CSV = """Date,Description,Amount,Ref
2026-01-05,SAFEWAY GROCERY,-87.43,REF-1
2026-01-06,ACME PAYROLL,2600.00,REF-2
"""


def test_sniff_delimiter():
    assert sniff_delimiter("a,b,c\n1,2,3") == ","
    assert sniff_delimiter("a;b;c\n1;2;3") == ";"


def test_parse_csv_bytes_headers_and_rows():
    result = parse_csv_bytes(SIGNED_CSV.encode())
    assert result.headers == ["Date", "Description", "Amount"]
    assert result.total_rows == 3
    assert result.rows[0]["Description"] == "SAFEWAY GROCERY"


def test_guess_field_mapping():
    result = parse_csv_bytes(DEBIT_CREDIT_CSV.encode())
    mapping = guess_field_mapping(result.headers)
    assert mapping["date"] == "Posted Date"
    assert mapping["debit"] == "Debit"
    assert mapping["credit"] == "Credit"
    assert mapping["description"] == "Details"


def test_parse_signed_amounts():
    config = CsvMappingConfig(
        columns={"date": "Date", "description": "Description", "amount": "Amount"},
        date_format="ymd",
        amount_mode="signed",
    )
    row = {"Date": "2026-01-05", "Description": "SAFEWAY GROCERY", "Amount": "-87.43"}
    txn, err = parse_row_to_raw(row, config, 1)
    assert err is None
    assert txn.posted_date.isoformat() == "2026-01-05"
    assert txn.amount == Decimal("-87.43")


def test_parse_debit_credit_columns():
    config = CsvMappingConfig(
        columns={
            "date": "Posted Date",
            "description": "Details",
            "debit": "Debit",
            "credit": "Credit",
        },
        date_format="mdy",
        amount_mode="debit_credit",
    )
    row = {"Posted Date": "01/05/2026", "Details": "SAFEWAY", "Debit": "87.43", "Credit": ""}
    txn, err = parse_row_to_raw(row, config, 1)
    assert err is None
    assert txn.amount == Decimal("-87.43")

    row2 = {"Posted Date": "01/06/2026", "Details": "PAYROLL", "Debit": "", "Credit": "2,600.00"}
    txn2, _ = parse_row_to_raw(row2, config, 2)
    assert txn2.amount == Decimal("2600.00")


def test_parse_amount_invert_and_parens():
    config = CsvMappingConfig(
        columns={"date": "Date", "amount": "Amount"},
        date_format="ymd",
        amount_mode="signed",
        invert_amounts=True,
    )
    row = {"Date": "2026-01-05", "Amount": "(87.43)"}
    txn, _ = parse_row_to_raw(row, config, 1)
    assert txn.amount == Decimal("87.43")


def test_dedupe_hash_stable_and_amount_normalized():
    h1 = build_dedupe_hash(
        account_id="acc",
        posted_date="2026-01-05",
        amount="12.4",
        payee="Safeway",
        description="GROCERY #1",
    )
    h2 = build_dedupe_hash(
        account_id="acc",
        posted_date="2026-01-05",
        amount="12.40",
        payee="safeway!",
        description="grocery   1",
    )
    h3 = build_dedupe_hash(
        account_id="acc",
        posted_date="2026-01-06",
        amount="12.40",
        payee="safeway",
        description="grocery 1",
    )
    assert h1 == h2
    assert h1 != h3
    assert len(h1) == 64


def test_csv_import_idempotent_via_api(client, db):
    from app.models.accounts import FinancialAccount

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])

    acct = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(acct)
    db.commit()

    config = {
        "account_id": str(acct.id),
        "columns": {
            "date": "Date",
            "description": "Description",
            "amount": "Amount",
            "external_id": "Ref",
        },
        "date_format": "ymd",
        "amount_mode": "signed",
    }
    rows = [
        {
            "Date": "2026-01-05",
            "Description": "SAFEWAY GROCERY",
            "Amount": "-87.43",
            "Ref": "REF-1",
        },
        {"Date": "2026-01-06", "Description": "ACME PAYROLL", "Amount": "2600.00", "Ref": "REF-2"},
    ]
    payload = {"file_name": "test.csv", "config": config, "rows": rows}

    r1 = client.post("/api/imports/commit", json=payload)
    assert r1.status_code == 201, r1.text
    b1 = r1.json()
    assert b1["rows_imported"] == 2
    assert b1["rows_duplicate"] == 0

    # Re-import the same file: everything is a duplicate.
    r2 = client.post("/api/imports/commit", json=payload)
    b2 = r2.json()
    assert b2["rows_imported"] == 0
    assert b2["rows_duplicate"] == 2

    assert db.query(Transaction).count() == 2

    # Rollback removes imported transactions.
    rb = client.delete(f"/api/imports/batches/{b1['id']}")
    assert rb.status_code == 200
    assert db.query(Transaction).count() == 0
    # Re-import again: succeeds, proving rollback is clean.
    r3 = client.post("/api/imports/commit", json=payload)
    assert r3.json()["rows_imported"] == 2


def test_duplicate_detection_without_external_id(client, db):
    from app.models.accounts import FinancialAccount

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(acct)
    db.commit()

    config = {
        "account_id": str(acct.id),
        "columns": {"date": "Date", "description": "Description", "amount": "Amount"},
        "date_format": "ymd",
        "amount_mode": "signed",
    }
    rows = [{"Date": "2026-01-05", "Description": "SAFEWAY GROCERY", "Amount": "-87.43"}]
    payload = {"file_name": "a.csv", "config": config, "rows": rows}
    assert client.post("/api/imports/commit", json=payload).json()["rows_imported"] == 1
    # Different file, same content, no external ids -> hash dedupe.
    payload["file_name"] = "b.csv"
    r2 = client.post("/api/imports/commit", json=payload).json()
    assert r2["rows_imported"] == 0
    assert r2["rows_duplicate"] == 1
    assert db.query(Transaction).count() == 1


def test_preview_flags_duplicates(client, db):
    from app.models.accounts import FinancialAccount

    data = register_bootstrap(client)
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(acct)
    db.commit()

    config = CsvMappingConfig(
        account_id=str(acct.id),
        columns={"date": "Date", "description": "Description", "amount": "Amount"},
        date_format="ymd",
        amount_mode="signed",
    )
    rows = [{"Date": "2026-01-05", "Description": "SAFEWAY GROCERY", "Amount": "-87.43"}]
    preview = preview_rows(["Date", "Description", "Amount"], rows, config, household_id, db)
    assert preview["rows"][0]["status"] == "new"

    # Import it, then preview again -> duplicate.
    from app.models.entities import User
    from app.services.imports import commit_csv_import

    user = db.query(User).first()
    commit_csv_import(
        db, household_id=household_id, user=user, file_name="x.csv", config=config, rows=rows
    )
    preview2 = preview_rows(["Date", "Description", "Amount"], rows, config, household_id, db)
    assert preview2["rows"][0]["status"] == "duplicate"
    assert preview2["rows"][0]["matched_transaction_id"]


def test_preview_validation_errors():
    config = CsvMappingConfig(
        columns={"date": "Date", "amount": "Amount"},
        date_format="ymd",
        amount_mode="signed",
    )
    rows = [
        {"Date": "not-a-date", "Amount": "-5.00"},
        {"Date": "2026-01-05", "Amount": "abc"},
    ]
    preview = preview_rows(["Date", "Amount"], rows, config, None, None)
    assert preview["error_count"] == 2


def test_example_csv_endpoint(client):
    register_bootstrap(client)
    resp = client.get("/api/imports/example.csv")
    assert resp.status_code == 200
    assert b"ACME CORP PAYROLL" in resp.content


def test_mapping_profiles_saved_and_reused(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    resp = client.post(
        "/api/imports/mappings",
        json={
            "name": "My Bank",
            "config": {
                "columns": {"date": "Date", "amount": "Amount"},
                "date_format": "mdy",
                "amount_mode": "signed",
            },
        },
    )
    assert resp.status_code == 201
    mappings = client.get("/api/imports/mappings").json()
    assert len(mappings) == 1
    assert mappings[0]["name"] == "My Bank"
    assert mappings[0]["config"]["date_format"] == "mdy"


def test_commit_creates_merchant_from_description_when_there_is_no_payee(client, db):
    """CSV files usually carry no payee column; merchants must still exist to be managed."""
    from app.models.accounts import FinancialAccount
    from app.models.transactions import Merchant
    from app.models.transactions import Transaction as Txn

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(acct)
    db.commit()

    config = {
        "account_id": str(acct.id),
        "columns": {"date": "Date", "description": "Description", "amount": "Amount"},
        "date_format": "ymd",
        "amount_mode": "signed",
    }
    rows = [{"Date": "2026-01-05", "Description": "POS PURCHASE SAFEWAY 1234", "Amount": "-87.43"}]
    body = {"file_name": "a.csv", "config": config, "rows": rows}
    assert client.post("/api/imports/commit", json=body).json()["rows_imported"] == 1

    txn = db.query(Txn).one()
    assert txn.payee is None
    assert txn.original_description == "POS PURCHASE SAFEWAY 1234"
    assert txn.merchant_id is not None
    assert db.query(Merchant).one().normalized_name == "pos purchase safeway 1234"


# --- Bank dialect coverage -------------------------------------------------
#
# PNC's "Download activity" export writes amounts as "- $480" / "+ $3619.22"
# (sign token, space, dollar sign, no decimals on whole amounts). Before this
# was handled, every row of a real 325-row statement failed with
# "missing or unparseable amount".

PNC_CSV = """Transaction Date,Transaction Description,Amount,Category
"2026-11-25","LIPA DIRECTPAY ACH DEBIT xxxxxx0782","- $480","Utilities"
"2026-11-25","MASTERCARD I-OSV PAYROLL082 ACH CREDIT 0OSV00LYbi","+ $3619.22","Paychecks"
"2026-11-24","GREATER LONG ISL PAYROLL ACH CREDIT xxxxxxxx1968TJJ","+ $4464.61","Paychecks"
"""


def test_pnc_amount_dialect_is_parsed():
    parsed = parse_csv_bytes(PNC_CSV.encode())
    config = CsvMappingConfig(
        columns={
            "date": "Transaction Date",
            "description": "Transaction Description",
            "amount": "Amount",
            "category": "Category",
        },
        date_format="ymd",
        amount_mode="signed",
    )
    rows = [parse_row_to_raw(row, config, i + 1)[0] for i, row in enumerate(parsed.rows)]
    assert [row.amount for row in rows] == [
        Decimal("-480"),
        Decimal("3619.22"),
        Decimal("4464.61"),
    ]
    assert rows[0].posted_date.isoformat() == "2026-11-25"
    assert rows[1].category_hint == "Paychecks"


def test_amount_shapes_across_bank_dialects():
    from app.imports.csv_import import _parse_amount

    cases = {
        "- $480": Decimal("-480"),
        "+ $3619.22": Decimal("3619.22"),
        "-$1,234.56": Decimal("-1234.56"),
        "$1,234.56": Decimal("1234.56"),
        "(87.43)": Decimal("-87.43"),
        "87.43-": Decimal("-87.43"),
        "45.00 CR": Decimal("45.00"),
        "45.00 DR": Decimal("-45.00"),
        "\u2212$15.00": Decimal("-15.00"),
        "1 234.56": Decimal("1234.56"),
        "": None,
        "-": None,
        "--": None,
        "abc": None,
    }
    for raw, expected in cases.items():
        assert _parse_amount(raw) == expected, raw


def test_parse_date_accepts_trailing_time():
    from app.imports.csv_import import _parse_date

    assert _parse_date("01/15/2026 00:00:00", None).isoformat() == "2026-01-15"
    assert _parse_date("2026-01-15T08:30:00", None).isoformat() == "2026-01-15"
    assert _parse_date("'01/15/2026'", None).isoformat() == "2026-01-15"


def test_csv_row_is_duplicate_of_connector_row_with_different_wording(client, db):
    """A bank CSV imported after a connector sync must not twin the rows.

    The bridge writes "Osv Payroll Mastercard" while the CSV says
    "MASTERCARD I-OSV PAYROLL082 ACH CREDIT" — same money, different text, so
    the description hash cannot see it. Amount + date is the safety net.
    """
    from app.models.accounts import FinancialAccount

    data = register_bootstrap(client)
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Spend (3029)", type="checking")
    db.add(acct)
    db.commit()

    synced = Transaction(
        household_id=household_id,
        account_id=acct.id,
        posted_date=date(2026, 11, 24),
        amount=Decimal("4464.61"),
        payee="Osv Payroll Mastercard",
        original_description="ACH CREDIT 0OSV00LYbi",
        status="posted",
        is_transfer=False,
        dedupe_hash="connector-hash",
    )
    db.add(synced)
    db.commit()

    config = CsvMappingConfig(
        account_id=str(acct.id),
        columns={"date": "Date", "description": "Description", "amount": "Amount"},
        date_format="ymd",
        amount_mode="signed",
    )
    rows = [
        {
            "Date": "2026-11-24",
            "Description": "GREATER LONG ISL PAYROLL ACH CREDIT 1968",
            "Amount": "+ $4464.61",
        }
    ]
    # Same day, same amount, one day of slack applies to the *other* direction.
    preview = preview_rows(["Date", "Description", "Amount"], rows, config, household_id, db)
    # Shared text (payroll / ach / credit) makes it a probable, not an exact,
    # restatement; either way it must not become a second transaction.
    assert preview["rows"][0]["status"] == "probable"
    assert preview["rows"][0]["matched_transaction_id"] == str(synced.id)

    late = [
        {"Date": "2026-11-20", "Description": "SOMETHING ELSE ENTIRELY", "Amount": "+ $4464.61"}
    ]
    preview2 = preview_rows(["Date", "Description", "Amount"], late, config, household_id, db)
    assert preview2["rows"][0]["status"] == "new"


def test_bank_category_hint_marks_internal_movements(client, db):
    """PNC labels card payments / transfers / trades; none of those is spending."""
    from app.models.accounts import FinancialAccount

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Spend (3029)", type="checking")
    db.add(acct)
    db.commit()

    rows = [
        {
            "Transaction Date": "2026-02-13",
            "Transaction Description": "GREATER LONG ISL PAYROLL ACH CREDIT",
            "Amount": "+ $4464.61",
            "Category": "Paychecks",
        },
        {
            "Transaction Date": "2026-02-14",
            "Transaction Description": "CHASE CARD AUTOPAY",
            "Amount": "- $1200",
            "Category": "Credit Card Payments",
        },
        {
            "Transaction Date": "2026-02-15",
            "Transaction Description": "ONLINE TRANSFER TO SAVINGS",
            "Amount": "- $500",
            "Category": "Transfers",
        },
        {
            "Transaction Date": "2026-02-16",
            "Transaction Description": "LIPA DIRECTPAY ACH DEBIT",
            "Amount": "- $480",
            "Category": "Utilities",
        },
        {
            "Transaction Date": "2026-02-17",
            "Transaction Description": "VANGUARD BUY",
            "Amount": "- $1000",
            "Category": "Securities Trades",
        },
    ]
    payload = {
        "file_name": "pnc.csv",
        "config": {
            "account_id": str(acct.id),
            "columns": {
                "date": "Transaction Date",
                "description": "Transaction Description",
                "amount": "Amount",
                "category": "Category",
            },
            "date_format": "ymd",
            "amount_mode": "signed",
        },
        "rows": rows,
    }
    result = client.post("/api/imports/commit", json=payload).json()
    assert result["rows_imported"] == 5

    stored = {t.original_description: t for t in db.query(Transaction).all()}
    assert stored["GREATER LONG ISL PAYROLL ACH CREDIT"].is_transfer is False
    # A card payment is never spending of its own, even with no card account in
    # the ledger: the money moved to another account of the household's, and
    # only the card's own purchases would count.
    assert stored["CHASE CARD AUTOPAY"].is_transfer is True
    assert stored["CHASE CARD AUTOPAY"].category.name == "Internal Transfer"
    assert stored["ONLINE TRANSFER TO SAVINGS"].is_transfer is True
    assert stored["ONLINE TRANSFER TO SAVINGS"].category.name == "Internal Transfer"
    assert stored["LIPA DIRECTPAY ACH DEBIT"].is_transfer is False
    # A brokerage contribution is not spending, and it is named for what it is.
    assert stored["VANGUARD BUY"].is_transfer is True
    assert stored["VANGUARD BUY"].category.name == "Investments"
    assert stored["VANGUARD BUY"].category.kind == "transfer"
    # The payroll row is recognised as income on the import path (via the bank's
    # "Paychecks" hint, which maps to Salary).
    assert stored["GREATER LONG ISL PAYROLL ACH CREDIT"].category_source == "import"


def test_bank_category_hint_creates_childcare_and_education(client, db):
    """Bank hints for childcare/education land in the new categories."""
    from app.models.accounts import FinancialAccount
    from app.models.transactions import Category, Transaction

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Spend (3029)", type="checking")
    db.add(acct)
    db.commit()

    rows = [
        {
            "Transaction Date": "2026-02-02",
            "Transaction Description": "BRIGHTWHEEL TUITION",
            "Amount": "- $180",
            "Category": "Child Care",
        },
        {
            "Transaction Date": "2026-02-03",
            "Transaction Description": "SUNY TUITION PAYMENT",
            "Amount": "- $1,200",
            "Category": "Education",
        },
    ]
    payload = {
        "file_name": "pnc.csv",
        "config": {
            "account_id": str(acct.id),
            "columns": {
                "date": "Transaction Date",
                "description": "Transaction Description",
                "amount": "Amount",
                "category": "Category",
            },
            "date_format": "ymd",
            "amount_mode": "signed",
        },
        "rows": rows,
    }
    assert client.post("/api/imports/commit", json=payload).json()["rows_imported"] == 2

    categories = {c.name: c for c in db.query(Category).filter_by(household_id=household_id)}
    stored = {t.original_description: t for t in db.query(Transaction).all()}
    assert stored["BRIGHTWHEEL TUITION"].category_id == categories["Childcare"].id
    assert stored["SUNY TUITION PAYMENT"].category_id == categories["Education"].id
    assert categories["Childcare"].is_essential is True
    assert categories["Education"].kind == "expense"


def test_bank_category_hint_files_haircuts_and_nails_as_personal_care(client, db):
    """Banks label grooming spend inconsistently; both labels are personal care."""
    from app.models.accounts import FinancialAccount
    from app.models.transactions import Category, Transaction

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Spend (3029)", type="checking")
    db.add(acct)
    db.commit()

    rows = [
        {
            "Transaction Date": "2026-02-02",
            "Transaction Description": "GREAT CLIPS #118",
            "Amount": "- $32",
            "Category": "Personal Care",
        },
        {
            "Transaction Date": "2026-02-03",
            "Transaction Description": "BELLA NAILS AND SPA",
            "Amount": "- $70",
            "Category": "Beauty",
        },
    ]
    payload = {
        "file_name": "pnc.csv",
        "config": {
            "account_id": str(acct.id),
            "columns": {
                "date": "Transaction Date",
                "description": "Transaction Description",
                "amount": "Amount",
                "category": "Category",
            },
            "date_format": "ymd",
            "amount_mode": "signed",
        },
        "rows": rows,
    }
    assert client.post("/api/imports/commit", json=payload).json()["rows_imported"] == 2

    categories = {c.name: c for c in db.query(Category).filter_by(household_id=household_id)}
    care = categories["Personal Care"]
    assert care.kind == "expense" and care.is_essential is False
    stored = {t.original_description: t for t in db.query(Transaction).all()}
    for description in ("GREAT CLIPS #118", "BELLA NAILS AND SPA"):
        assert stored[description].category_id == care.id, description
        assert stored[description].category_source == "import"


def test_bank_category_hint_maps_to_household_category(client, db):
    """PNC tags each row; 'Utilities' should land in the household's Utilities."""
    from app.models.accounts import FinancialAccount
    from app.models.transactions import Category

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Spend (3029)", type="checking")
    db.add(acct)
    db.commit()

    rows = [
        {
            "Transaction Date": "2026-02-02",
            "Transaction Description": "LIPA DIRECTPAY ACH DEBIT",
            "Amount": "- $480",
            "Category": "Utilities",
        },
        {
            "Transaction Date": "2026-02-03",
            "Transaction Description": "VERIZON PAYMENTREC ACH",
            "Amount": "- $34.99",
            "Category": "Phone",
        },
        {
            "Transaction Date": "2026-02-04",
            "Transaction Description": "REGULAR PAYMENT",
            "Amount": "- $2,500",
            "Category": "Mortgage",
        },
        {
            "Transaction Date": "2026-02-05",
            "Transaction Description": "IRS USATAXPYMT ACH",
            "Amount": "- $3,310.02",
            "Category": "Taxes",
        },
        {
            "Transaction Date": "2026-02-06",
            "Transaction Description": "GREATER LONG ISL PAYROLL",
            "Amount": "+ $4464.61",
            "Category": "Paychecks",
        },
        {
            "Transaction Date": "2026-02-07",
            "Transaction Description": "SOMETHING VAGUE",
            "Amount": "- $20",
            "Category": "Other Expenses",
        },
    ]
    payload = {
        "file_name": "pnc.csv",
        "config": {
            "account_id": str(acct.id),
            "columns": {
                "date": "Transaction Date",
                "description": "Transaction Description",
                "amount": "Amount",
                "category": "Category",
            },
            "date_format": "ymd",
            "amount_mode": "signed",
        },
        "rows": rows,
    }
    assert client.post("/api/imports/commit", json=payload).json()["rows_imported"] == 6

    categories = {c.name: c for c in db.query(Category).filter_by(household_id=household_id)}
    stored = {t.original_description: t for t in db.query(Transaction).all()}
    expected = {
        "LIPA DIRECTPAY ACH DEBIT": "Utilities",
        "VERIZON PAYMENTREC ACH": "Internet & Phone",
        "REGULAR PAYMENT": "Mortgage",
        "IRS USATAXPYMT ACH": "Taxes",
        "GREATER LONG ISL PAYROLL": "Salary",
    }
    for description, name in expected.items():
        assert stored[description].category_id == categories[name].id, description
        assert stored[description].category_source == "import"
    # Taxes is a starter essential category, so the importer reuses it.
    assert categories["Taxes"].kind == "expense"
    # A hint with no counterpart is left alone rather than forced.
    assert stored["SOMETHING VAGUE"].category_id is None
    assert stored["SOMETHING VAGUE"].category_source == "none"


def test_user_category_is_not_replaced_by_a_bank_hint(client, db):
    """A rule or a manual choice outranks the bank's label."""
    from sqlalchemy import select

    from app.models.accounts import FinancialAccount
    from app.models.transactions import CategorizationRule, Category

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Spend (3029)", type="checking")
    utilities = db.scalar(
        select(Category).where(Category.household_id == household_id, Category.name == "Utilities")
    )
    insurance = db.scalar(
        select(Category).where(Category.household_id == household_id, Category.name == "Insurance")
    )
    assert utilities is not None and insurance is not None
    db.add(acct)
    db.add(
        CategorizationRule(
            household_id=household_id,
            description_pattern="lipa",
            category_id=insurance.id,
            priority=10,
        )
    )
    db.commit()

    payload = {
        "file_name": "pnc.csv",
        "config": {
            "account_id": str(acct.id),
            "columns": {
                "date": "Transaction Date",
                "description": "Transaction Description",
                "amount": "Amount",
                "category": "Category",
            },
            "date_format": "ymd",
            "amount_mode": "signed",
        },
        "rows": [
            {
                "Transaction Date": "2026-02-02",
                "Transaction Description": "LIPA DIRECTPAY",
                "Amount": "- $480",
                "Category": "Utilities",
            }
        ],
    }
    client.post("/api/imports/commit", json=payload)
    txn = db.query(Transaction).filter_by(original_description="LIPA DIRECTPAY").one()
    assert txn.category_id == insurance.id
    assert txn.category_source == "system"


def test_duplicate_rows_take_the_bank_category_when_the_connector_left_it_blank(client, db):
    """A connector row with no category must not stay blank just because the CSV
    row describing the same transaction was classified as a duplicate."""
    from decimal import Decimal

    from app.models.accounts import FinancialAccount

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Spend (3029)", type="checking")
    db.add(acct)
    db.commit()

    existing = Transaction(
        household_id=household_id,
        account_id=acct.id,
        posted_date=date(2026, 4, 14),
        amount=Decimal("-3310.02"),
        payee="IRS",
        original_description="IRS USATAXPYMT",
        status="posted",
        is_transfer=False,
        category_source="none",
    )
    db.add(existing)
    db.commit()

    payload = {
        "file_name": "taxes.csv",
        "config": {
            "account_id": str(acct.id),
            "columns": {
                "date": "Transaction Date",
                "description": "Transaction Description",
                "amount": "Amount",
                "category": "Category",
            },
            "date_format": "ymd",
            "amount_mode": "signed",
        },
        "rows": [
            {
                "Transaction Date": "2026-04-15",
                "Transaction Description": "IRS USATAXPYMT 3103143509071",
                "Amount": "- $3310.02",
                "Category": "Taxes",
            },
        ],
    }
    result = client.post("/api/imports/commit", json=payload).json()
    assert result["rows_duplicate"] == 1
    assert result["rows_imported"] == 0

    db.refresh(existing)
    assert existing.category_source == "import"
    assert existing.category is not None and existing.category.name == "Taxes"


def test_over_long_description_still_imports(client, db):
    """A malformed description must not abort the import.

    Merchant names live in varchar(200) columns; an over-long description (a
    statement footer absorbed into a merchant, for instance) used to raise
    StringDataRightTruncation and kill the whole commit with a 500.
    """
    from app.models.accounts import FinancialAccount
    from app.models.entities import User
    from app.models.transactions import Merchant, Transaction
    from app.services.imports import commit_csv_import, get_or_create_merchant

    data = register_bootstrap(client)
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Card", type="credit_card")
    db.add(acct)
    db.commit()

    long_name = "WHOLEFDS HTS 10787 HUNTINGTON ST NY 2026 Totals Year-to-Date " * 4
    merchant = get_or_create_merchant(db, household_id, long_name)
    assert merchant is not None
    assert len(merchant.name) <= 200
    assert len(merchant.normalized_name) <= 200
    # The truncated key is still what a second lookup matches on.
    again = get_or_create_merchant(db, household_id, long_name)
    assert again.id == merchant.id
    assert db.query(Merchant).count() == 1

    config = CsvMappingConfig(
        account_id=str(acct.id),
        columns={"date": "Date", "description": "Description", "amount": "Amount"},
        date_format="ymd",
        amount_mode="signed",
    )
    rows = [{"Date": "2026-01-05", "Description": long_name, "Amount": "-87.43"}]
    user = db.query(User).first()
    result = commit_csv_import(
        db,
        household_id=household_id,
        user=user,
        file_name="long.csv",
        config=config,
        rows=rows,
    )
    assert result.rows_imported == 1
    stored = db.query(Transaction).filter(Transaction.account_id == acct.id).one()
    assert stored.merchant_id == merchant.id


def _signed_config(acct, **extra):
    config = {
        "account_id": str(acct.id),
        "columns": {"date": "Date", "description": "Description", "amount": "Amount"},
        "date_format": "ymd",
        "amount_mode": "signed",
    }
    config.update(extra)
    return config


def _commit(client, acct, rows, *, file_name="a.csv", **extra):
    return client.post(
        "/api/imports/commit",
        json={"file_name": file_name, "config": _signed_config(acct, **extra), "rows": rows},
    ).json()


def _account(db, household_id):
    from app.models.accounts import FinancialAccount

    acct = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(acct)
    db.commit()
    return acct


def test_lone_amount_and_date_match_is_not_a_duplicate(client, db):
    """R2: one same-amount row on an adjacent day is a coincidence, not a match.

    The old heuristic returned the only candidate unconditionally, so two
    different merchants charging 42.00 a day apart collapsed into one row and
    the household silently lost a charge.
    """
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = _account(db, household_id)

    first = _commit(
        client,
        acct,
        [{"Date": "2026-02-01", "Description": "HARBOR FREIGHT TOOLS", "Amount": "-42.00"}],
    )
    second = _commit(
        client,
        acct,
        [{"Date": "2026-02-02", "Description": "BLUE BOTTLE COFFEE", "Amount": "-42.00"}],
        file_name="b.csv",
    )

    assert first["rows_imported"] == 1
    assert second["rows_imported"] == 1
    assert second["rows_duplicate"] == 0
    assert db.query(Transaction).count() == 2
    statuses = {r.status for r in db.query(Transaction).all()}
    assert statuses == {"posted"}


def test_same_amount_three_days_apart_is_never_touched(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = _account(db, household_id)
    db.add(
        Transaction(
            household_id=household_id,
            account_id=acct.id,
            posted_date=date(2026, 3, 1),
            amount=Decimal("19.99"),
            payee="Streaming Co",
            original_description="STREAMING CO",
            status="posted",
            dedupe_hash="outside-slack",
        )
    )
    db.commit()

    result = _commit(
        client,
        acct,
        [{"Date": "2026-03-04", "Description": "STREAMING CO", "Amount": "-19.99"}],
    )
    assert result["rows_imported"] == 1
    assert result["rows_duplicate"] == 0
    assert db.query(Transaction).count() == 2


def test_pending_row_is_promoted_when_the_statement_posts_it(client, db):
    """R3: a connector's pending row must become posted, not stay invisible."""
    from app.analytics.spending import spending_by_category
    from app.imports.csv_import import RawTransaction
    from app.models.entities import User
    from app.models.imports import ImportBatch, ImportRecord
    from app.services.imports import commit_raw_transactions, delete_import_batch

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    user = db.query(User).filter(User.household_id == household_id).one()
    acct = _account(db, household_id)

    raw = RawTransaction(
        external_id="bank-123",
        posted_date=date(2026, 4, 1),
        amount=Decimal("-31.50"),
        payee="Corner Cafe",
        description="CORNER CAFE PENDING",
        is_pending=True,
        raw={"provider": "bridge", "state": "pending"},
    )
    first = commit_raw_transactions(
        db,
        household_id=household_id,
        user=user,
        source_type="simplefin",
        file_name=None,
        account_id=str(acct.id),
        institution_id=None,
        items=[(raw, None, raw.raw)],
        mapping_config=None,
    )
    txn = db.query(Transaction).one()
    assert txn.status == "pending"
    assert spending_by_category(
        db, household_id, start_date=date(2026, 4, 1), end_date=date(2026, 4, 30)
    )["metrics"]["total_spending"] == 0

    second = _commit(
        client,
        acct,
        [{"Date": "2026-04-01", "Description": "CORNER CAFE", "Amount": "-31.50"}],
        file_name="statement.csv",
    )

    db.refresh(txn)
    assert txn.status == "posted"
    assert second["rows_updated"] == 1
    assert second["rows_imported"] == 0
    assert spending_by_category(
        db, household_id, start_date=date(2026, 4, 1), end_date=date(2026, 4, 30)
    )["metrics"]["total_spending"] == 31.50

    # Both payloads survive: the bridge's pending version and the statement's.
    records = db.query(ImportRecord).order_by(ImportRecord.row_number).all()
    assert len(records) == 2
    assert {r.batch_id for r in records} == {first.id, uuid.UUID(second["id"])}
    assert any(r.raw_data.get("state") == "pending" for r in records)
    assert any(r.status == "updated" for r in records)
    assert db.query(ImportBatch).count() == 2

    # Rolling back the batch that promoted the row must not delete it.
    delete_import_batch(db, household_id, second["id"])
    assert db.get(Transaction, txn.id) is not None
    db.refresh(txn)
    assert txn.status == "posted"


def test_hand_categorised_pending_row_is_left_alone(client, db):
    from app.models.transactions import Category

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = _account(db, household_id)
    cat = db.query(Category).filter(Category.household_id == household_id).first()
    txn = Transaction(
        household_id=household_id,
        account_id=acct.id,
        posted_date=date(2026, 5, 1),
        amount=Decimal("-9.00"),
        payee="Corner Cafe",
        original_description="CORNER CAFE",
        category_id=cat.id,
        category_source="user",
        status="pending",
        source_transaction_id="bank-999",
        dedupe_hash="pending-hash",
    )
    db.add(txn)
    db.commit()

    result = _commit(
        client,
        acct,
        [{"Date": "2026-05-01", "Description": "CORNER CAFE", "Amount": "-9.00"}],
    )
    db.refresh(txn)
    assert txn.status == "pending"
    assert txn.category_id == cat.id
    assert txn.category_source == "user"
    assert result["rows_updated"] == 0
    assert result["rows_duplicate"] == 1


def test_corrected_amount_updates_the_exact_source_row(client, db):
    """Only an external-id identity may rewrite money; text matches may not."""
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = _account(db, household_id)
    result = _commit(
        client,
        acct,
        [{"Date": "2026-06-01", "Description": "FUEL STOP", "Amount": "-40.00", "Ref": "txn-77"}],
        columns={
            "date": "Date",
            "description": "Description",
            "amount": "Amount",
            "external_id": "Ref",
        },
    )
    assert result["rows_imported"] == 1

    corrected = _commit(
        client,
        acct,
        [{"Date": "2026-06-01", "Description": "FUEL STOP", "Amount": "-46.25", "Ref": "txn-77"}],
        columns={
            "date": "Date",
            "description": "Description",
            "amount": "Amount",
            "external_id": "Ref",
        },
        file_name="corrected.csv",
    )
    txn = db.query(Transaction).one()
    assert corrected["rows_updated"] == 1
    assert corrected["rows_imported"] == 0
    assert txn.amount == Decimal("-46.25")
    assert db.query(Transaction).count() == 1
