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


def test_second_registration_without_session_is_forbidden(client):
    register_bootstrap(client, email="first@example.com")
    # A still-authenticated client may invite users...
    resp = client.post("/api/auth/register", json={
        "email": "second@example.com",
        "password": "correct-horse-battery",
        "display_name": "B",
        "household_name": "Other",
    })
    assert resp.status_code == 201  # owner session -> invitation allowed
    # ...but an anonymous client cannot register once a household exists.
    client.post("/api/auth/logout")
    resp2 = client.post("/api/auth/register", json={
        "email": "third@example.com",
        "password": "correct-horse-battery",
        "display_name": "C",
        "household_name": "Other",
    })
    assert resp2.status_code == 403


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
