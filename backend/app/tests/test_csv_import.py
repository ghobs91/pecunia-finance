"""CSV parsing, deduplication, and idempotent imports."""

import uuid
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
        columns={"date": "Posted Date", "description": "Details", "debit": "Debit", "credit": "Credit"},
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
        date_format="ymd", amount_mode="signed", invert_amounts=True,
    )
    row = {"Date": "2026-01-05", "Amount": "(87.43)"}
    txn, _ = parse_row_to_raw(row, config, 1)
    assert txn.amount == Decimal("87.43")


def test_dedupe_hash_stable_and_amount_normalized():
    h1 = build_dedupe_hash(account_id="acc", posted_date="2026-01-05", amount="12.4",
                           payee="Safeway", description="GROCERY #1")
    h2 = build_dedupe_hash(account_id="acc", posted_date="2026-01-05", amount="12.40",
                           payee="safeway!", description="grocery   1")
    h3 = build_dedupe_hash(account_id="acc", posted_date="2026-01-06", amount="12.40",
                           payee="safeway", description="grocery 1")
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
        "columns": {"date": "Date", "description": "Description", "amount": "Amount", "external_id": "Ref"},
        "date_format": "ymd",
        "amount_mode": "signed",
    }
    rows = [
        {"Date": "2026-01-05", "Description": "SAFEWAY GROCERY", "Amount": "-87.43", "Ref": "REF-1"},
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
        date_format="ymd", amount_mode="signed",
    )
    rows = [{"Date": "2026-01-05", "Description": "SAFEWAY GROCERY", "Amount": "-87.43"}]
    preview = preview_rows(["Date", "Description", "Amount"], rows, config, household_id, db)
    assert preview["rows"][0]["status"] == "new"

    # Import it, then preview again -> duplicate.
    from app.models.entities import User
    from app.services.imports import commit_csv_import

    user = db.query(User).first()
    commit_csv_import(db, household_id=household_id, user=user, file_name="x.csv",
                      config=config, rows=rows)
    preview2 = preview_rows(["Date", "Description", "Amount"], rows, config, household_id, db)
    assert preview2["rows"][0]["status"] == "duplicate"
    assert preview2["rows"][0]["matched_transaction_id"]


def test_preview_validation_errors():
    config = CsvMappingConfig(
        columns={"date": "Date", "amount": "Amount"},
        date_format="ymd", amount_mode="signed",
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
    resp = client.post("/api/imports/mappings", json={
        "name": "My Bank",
        "config": {
            "columns": {"date": "Date", "amount": "Amount"},
            "date_format": "mdy", "amount_mode": "signed",
        },
    })
    assert resp.status_code == 201
    mappings = client.get("/api/imports/mappings").json()
    assert len(mappings) == 1
    assert mappings[0]["name"] == "My Bank"
    assert mappings[0]["config"]["date_format"] == "mdy"
