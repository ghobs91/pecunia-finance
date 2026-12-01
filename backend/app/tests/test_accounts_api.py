"""Account creation/update API, including liability sign normalization."""

from app.models.accounts import FinancialAccount
from app.tests.helpers import csrf_headers, login, register_bootstrap


def _create_account(client, payload):
    return client.post("/api/accounts", json=payload)


def test_create_asset_account_stores_positive_balance(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    resp = _create_account(client, {
        "name": "Primary Checking",
        "type": "checking",
        "account_number_last4": "4821",
        "current_balance": 5000.25,
    })
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["current_balance"] == 5000.25
    assert body["masked_number"] == "Primary Checking •••4821"

    acct = db.query(FinancialAccount).one()
    assert float(acct.current_balance) == 5000.25


def test_create_liability_account_negates_owed_balance(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    resp = _create_account(client, {
        "name": "Rewards Card",
        "type": "credit_card",
        "account_number_last4": "9102",
        "current_balance": 920.55,
    })
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["current_balance"] == -920.55

    acct = db.query(FinancialAccount).one()
    assert float(acct.current_balance) == -920.55


def test_update_liability_balance_normalized(client, db):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    resp = _create_account(client, {"name": "Card", "type": "credit_card", "current_balance": 100})
    account_id = resp.json()["id"]

    updated = client.patch(f"/api/accounts/{account_id}", json={"current_balance": 350})
    assert updated.status_code == 200
    assert updated.json()["current_balance"] == -350.0

    # Negative (credit balance) passes through unchanged.
    updated2 = client.patch(f"/api/accounts/{account_id}", json={"current_balance": -25})
    assert updated2.json()["current_balance"] == -25.0


def test_create_account_requires_csrf_and_member(client, db):
    data = register_bootstrap(client)
    # No CSRF header -> 403.
    resp = client.post("/api/accounts", json={"name": "X", "type": "checking"})
    assert resp.status_code == 403

    # Viewer cannot create.
    client.headers.update(csrf_headers(client, data))
    client.post("/api/auth/register", json={
        "email": "viewer3@example.com", "password": "correct-horse-battery",
        "display_name": "V", "role": "viewer",
    })
    client.post("/api/auth/logout")
    viewer = login(client, "viewer3@example.com", "correct-horse-battery")
    client.headers.update(csrf_headers(client, viewer))
    resp = client.post("/api/accounts", json={"name": "X", "type": "checking"})
    assert resp.status_code == 403


def test_institution_can_be_renamed(client, db):
    """Account names come from the bank, so the household must be able to fix
    the institution label a connector guessed."""
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    created = client.post("/api/institutions", json={"name": "PNC", "connector_type": "simplefin"})
    assert created.status_code == 201, created.text
    institution_id = created.json()["id"]
    assert created.json()["parent_institution_id"] is None

    renamed = client.patch(
        f"/api/institutions/{institution_id}",
        json={"name": "PNC Bank (SimpleFIN)", "website": "https://pnc.com"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "PNC Bank (SimpleFIN)"
    assert renamed.json()["website"] == "https://pnc.com"

    listed = {i["id"]: i for i in client.get("/api/institutions").json()}
    assert listed[institution_id]["name"] == "PNC Bank (SimpleFIN)"


def test_institution_rename_validates_and_scopes_to_household(client, db):
    import uuid

    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    institution_id = client.post(
        "/api/institutions", json={"name": "Bank", "connector_type": "simplefin"}
    ).json()["id"]

    empty = client.patch(f"/api/institutions/{institution_id}", json={"name": "  "})
    assert empty.status_code == 422

    missing = client.patch(f"/api/institutions/{uuid.uuid4()}", json={"name": "Nope"})
    assert missing.status_code == 404
