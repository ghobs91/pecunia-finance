"""R1: server-side import sessions.

The browser uploads once; parse keeps the bytes and returns a token, commit
re-reads the file in 1,000-row chunks. These tests exercise the real HTTP
surface, the real on-disk session store, and the real database.
"""

import json
import time
import uuid
from datetime import date, timedelta

import pytest

from app.models.accounts import FinancialAccount
from app.models.imports import ImportBatch
from app.models.transactions import Transaction
from app.services import import_sessions
from app.tests.helpers import csrf_headers, register_bootstrap

BASE = date(2026, 1, 1)
PASSWORD = "correct-horse-battery"


def _csv(row_count: int) -> bytes:
    lines = ["Date,Description,Amount"]
    for i in range(row_count):
        day = BASE + timedelta(days=i % 28)
        lines.append(f"{day.isoformat()},MERCHANT {i},-{(i % 900) + 1}.{i % 100:02d}")
    return ("\n".join(lines) + "\n").encode()


def _setup(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    household_id = uuid.UUID(data["user"]["household_id"])
    acct = FinancialAccount(household_id=household_id, name="Checking", type="checking")
    db.add(acct)
    db.commit()
    return household_id, str(acct.id)


def _config(acct_id: str) -> dict:
    return {
        "account_id": acct_id,
        "columns": {"date": "Date", "description": "Description", "amount": "Amount"},
        "date_format": "ymd",
        "amount_mode": "signed",
    }


def _upload(client, content: bytes, name="statement.csv"):
    return client.post(
        "/api/imports/parse",
        files={"file": (name, content, "text/csv")},
    )


def test_five_thousand_rows_commit_in_one_batch(client, db, tmp_path, monkeypatch):
    monkeypatch.setattr(import_sessions.settings, "import_dir", str(tmp_path))
    _household_id, acct_id = _setup(client, db)

    parsed = _upload(client, _csv(5000))
    assert parsed.status_code == 200, parsed.text
    body = parsed.json()
    assert body["total_rows"] == 5000
    assert body["truncated"] is True
    assert len(body["rows"]) == 500
    assert body["session_token"]

    committed = client.post(
        "/api/imports/commit",
        json={"session_token": body["session_token"], "config": _config(acct_id)},
    )
    assert committed.status_code == 201, committed.text
    batch = committed.json()
    assert batch["rows_total"] == 5000
    assert batch["rows_imported"] == 5000
    assert batch["rows_error"] == 0
    assert db.query(Transaction).count() == 5000
    assert db.query(ImportBatch).count() == 1
    assert not list(tmp_path.glob("*.csv"))


def test_over_the_hard_limit_imports_nothing(client, db, tmp_path, monkeypatch):
    monkeypatch.setattr(import_sessions.settings, "import_dir", str(tmp_path))
    _household_id, acct_id = _setup(client, db)

    parsed = _upload(client, _csv(5001))
    assert parsed.status_code == 413, parsed.text
    assert "5,001" in parsed.json()["detail"]
    assert db.query(Transaction).count() == 0
    assert db.query(ImportBatch).count() == 0


def test_session_is_single_use(client, db, tmp_path, monkeypatch):
    monkeypatch.setattr(import_sessions.settings, "import_dir", str(tmp_path))
    _household_id, acct_id = _setup(client, db)
    token = _upload(client, _csv(3)).json()["session_token"]

    once = client.post(
        "/api/imports/commit",
        json={"session_token": token, "config": _config(acct_id)},
    )
    assert once.status_code == 201, once.text
    assert once.json()["rows_imported"] == 3

    again = client.post(
        "/api/imports/commit",
        json={"session_token": token, "config": _config(acct_id)},
    )
    assert again.status_code == 404
    assert db.query(Transaction).count() == 3


def test_session_is_scoped_to_its_household(client, db, tmp_path, monkeypatch):
    monkeypatch.setattr(import_sessions.settings, "import_dir", str(tmp_path))
    household_id, _acct_id = _setup(client, db)
    token = _upload(client, _csv(3)).json()["session_token"]

    with pytest.raises(import_sessions.ImportSessionError):
        import_sessions.load_session(token, uuid.uuid4())
    # A failed cross-household read must not destroy the owner's session.
    session = import_sessions.load_session(token, household_id)
    assert session.total_rows == 3
    assert session.path.exists()


def test_expired_session_is_rejected(client, db, tmp_path, monkeypatch):
    monkeypatch.setattr(import_sessions.settings, "import_dir", str(tmp_path))
    _household_id, acct_id = _setup(client, db)
    token = _upload(client, _csv(2)).json()["session_token"]

    meta = tmp_path / f"{token}.json"
    payload = json.loads(meta.read_text())
    payload["created_at"] = time.time() - import_sessions.SESSION_TTL_SECONDS - 5
    meta.write_text(json.dumps(payload))

    response = client.post(
        "/api/imports/commit",
        json={"session_token": token, "config": _config(acct_id)},
    )
    assert response.status_code == 404
    assert db.query(Transaction).count() == 0
    assert not meta.exists()
    assert not (tmp_path / f"{token}.csv").exists()


def test_reimporting_the_same_file_inserts_nothing(client, db, tmp_path, monkeypatch):
    monkeypatch.setattr(import_sessions.settings, "import_dir", str(tmp_path))
    _household_id, acct_id = _setup(client, db)
    content = _csv(5)

    first = _upload(client, content).json()
    first_batch = client.post(
        "/api/imports/commit",
        json={"session_token": first["session_token"], "config": _config(acct_id)},
    ).json()
    assert first_batch["rows_imported"] == 5

    second = _upload(client, content, name="again.csv").json()
    second_batch = client.post(
        "/api/imports/commit",
        json={"session_token": second["session_token"], "config": _config(acct_id)},
    ).json()
    assert second_batch["rows_imported"] == 0
    assert second_batch["rows_duplicate"] == 5
    assert db.query(Transaction).count() == 5
