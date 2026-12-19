"""Authentication: bootstrap, login, rate limiting, roles, CSRF."""

import uuid

from app.models.entities import User
from app.tests.helpers import csrf_headers, login, register_bootstrap


def test_bootstrap_registration_creates_owner(client, db):
    data = register_bootstrap(client)
    assert data["user"]["role"] == "owner"
    assert data["csrf_token"]
    assert "pecunia_session" in client.cookies

    user = db.query(User).filter(User.email == "owner@example.com").one()
    assert user.role.value == "owner"
    assert user.password_hash.startswith("$argon2")


def test_open_registration_creates_new_household(client, db):
    """Default: anonymous users may create their own household."""
    first = register_bootstrap(client, email="first@example.com")
    client.post("/api/auth/logout")
    resp = client.post("/api/auth/register", json={
        "email": "second@example.com",
        "password": "correct-horse-battery",
        "display_name": "B",
        "household_name": "Other Household",
    })
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["user"]["role"] == "owner"
    assert body["user"]["household_id"] != first["user"]["household_id"]
    from app.models.entities import Household

    assert db.query(Household).count() == 2
    second = db.query(User).filter(User.email == "second@example.com").one()
    assert str(second.household_id) == body["user"]["household_id"]


def test_registration_closed_when_disabled(client, db, monkeypatch):
    """With ALLOW_OPEN_REGISTRATION=false, anonymous registration is refused."""
    from app.config import settings as s

    monkeypatch.setattr(s, "allow_open_registration", False)
    register_bootstrap(client, email="first@example.com")
    client.post("/api/auth/logout")
    resp = client.post("/api/auth/register", json={
        "email": "second@example.com",
        "password": "correct-horse-battery",
        "display_name": "B",
        "household_name": "Other",
    })
    assert resp.status_code == 403
    # Bootstrap-status reflects the setting.
    status = client.get("/api/auth/bootstrap-status").json()
    assert status["has_household"] is True
    assert status["allow_open_registration"] is False


def test_owner_can_invite_member(client, db):
    owner = register_bootstrap(client)
    client.headers.update(csrf_headers(client, owner))
    resp = client.post("/api/auth/register", json={
        "email": "member@example.com",
        "password": "correct-horse-battery",
        "display_name": "Member",
        "role": "member",
    })
    assert resp.status_code == 201
    member = db.query(User).filter(User.email == "member@example.com").one()
    assert member.role.value == "member"
    assert member.household_id == uuid.UUID(owner["user"]["household_id"])


def test_invite_does_not_swap_the_inviters_session(client, db):
    """Regression: inviting used to overwrite the inviter's session cookie."""
    owner = register_bootstrap(client)
    client.headers.update(csrf_headers(client, owner))
    before = client.get("/api/auth/me").json()

    resp = client.post("/api/auth/register", json={
        "email": "member@example.com",
        "password": "correct-horse-battery",
        "display_name": "Member",
        "role": "member",
    })
    assert resp.status_code == 201
    body = resp.json()
    # No session for the invitee is minted in the inviter's browser.
    assert "csrf_token" not in body
    assert body["user"]["email"] == "member@example.com"

    after = client.get("/api/auth/me").json()
    assert after["id"] == before["id"]
    assert after["email"] == "owner@example.com"

    # The invitee can still log in with the password the owner set.
    login(client, "member@example.com", "correct-horse-battery")
    assert client.get("/api/auth/me").json()["email"] == "member@example.com"


def test_login_logout_me(client):
    register_bootstrap(client)
    client.post("/api/auth/logout")

    data = login(client, "owner@example.com", "correct-horse-battery")
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "owner@example.com"

    client.headers.update(csrf_headers(client, data))
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_wrong_password_rejected(client):
    register_bootstrap(client)
    client.post("/api/auth/logout")
    resp = client.post("/api/auth/login", json={
        "email": "owner@example.com", "password": "wrong-password-here"
    })
    assert resp.status_code == 401


def test_login_rate_limited(client):
    register_bootstrap(client)
    client.post("/api/auth/logout")
    for _ in range(5):
        resp = client.post("/api/auth/login", json={
            "email": "owner@example.com", "password": "wrong-password-here"
        })
        assert resp.status_code == 401
    resp = client.post("/api/auth/login", json={
        "email": "owner@example.com", "password": "correct-horse-battery"
    })
    assert resp.status_code == 429


def test_viewer_cannot_modify_accounts(client, db):
    owner = register_bootstrap(client)
    client.headers.update(csrf_headers(client, owner))
    client.post("/api/auth/register", json={
        "email": "viewer@example.com",
        "password": "correct-horse-battery",
        "display_name": "Viewer",
        "role": "viewer",
    })
    client.post("/api/auth/logout")
    viewer = login(client, "viewer@example.com", "correct-horse-battery")
    client.headers.update(csrf_headers(client, viewer))

    resp = client.post("/api/accounts", json={"name": "Nope", "type": "checking"})
    assert resp.status_code == 403
    assert client.get("/api/accounts").status_code == 200  # reads allowed


def test_csrf_required_for_mutations(client):
    register_bootstrap(client)
    resp = client.post("/api/accounts", json={"name": "X", "type": "checking"})
    assert resp.status_code == 403


def test_new_household_starts_with_starter_categories(client):
    """A household created through the public API must not start with an empty category list."""
    data = register_bootstrap(client, email="starter@example.com")
    assert data["user"]["role"] == "owner"

    categories = client.get("/api/categories").json()
    names = {c["name"] for c in categories}
    assert {"Groceries", "Mortgage", "Subscriptions", "Salary", "Childcare", "Education"} <= names
    assert "Housing" not in names
    # Discretionary personal care (haircuts, nails, spa) has no better home.
    assert "Personal Care" in names
    # Goods for the home.
    assert "Home Goods" in names and "Household" not in names
    assert all(c["kind"] in {"income", "expense", "transfer", "uncategorized"} for c in categories)
