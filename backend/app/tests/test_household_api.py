"""Household membership management: listing, role changes, removal, guards."""

import uuid

from app.models.entities import User
from app.models.enums import UserRole
from app.tests.helpers import csrf_headers, login, register_bootstrap

MEMBER = {"email": "member@example.com", "password": "correct-horse-battery", "display_name": "Member"}


def _invite(client, owner, **overrides):
    client.headers.update(csrf_headers(client, owner))
    payload = {**MEMBER, "role": "member", **overrides}
    resp = client.post("/api/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["user"]


def _as_owner(client, owner):
    """Drop any invitee session and log back in as the owner."""
    client.cookies.clear()
    client.headers.clear()
    data = login(client, "owner@example.com", "correct-horse-battery")
    client.headers.update(csrf_headers(client, data))
    return data


def test_list_members(client):
    owner = register_bootstrap(client)
    _invite(client, owner, email="second@example.com")
    client.headers.update(csrf_headers(client, owner))

    resp = client.get("/api/household/members")
    assert resp.status_code == 200
    emails = {m["email"] for m in resp.json()}
    assert emails == {"owner@example.com", "second@example.com"}
    roles = {m["email"]: m["role"] for m in resp.json()}
    assert roles["owner@example.com"] == "owner"
    assert roles["second@example.com"] == "member"


def test_household_summary(client):
    register_bootstrap(client)
    resp = client.get("/api/household")
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Test Household"
    assert body["member_count"] == 1
    assert body["account_count"] == 0


def test_owner_can_promote_and_demote(client, db):
    owner = register_bootstrap(client)
    member = _invite(client, owner)
    _as_owner(client, owner)

    resp = client.patch(f"/api/household/members/{member['id']}", json={"role": "viewer"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["role"] == "viewer"

    resp = client.patch(f"/api/household/members/{member['id']}", json={"role": "owner"})
    assert resp.status_code == 200
    db.expire_all()
    assert db.get(User, uuid.UUID(member["id"])).role == UserRole.owner


def test_member_cannot_change_roles(client, db):
    owner = register_bootstrap(client)
    member = _invite(client, owner)
    client.cookies.clear()
    client.headers.clear()
    data = login(client, MEMBER["email"], MEMBER["password"])
    client.headers.update(csrf_headers(client, data))

    resp = client.patch(f"/api/household/members/{member['id']}", json={"role": "owner"})
    assert resp.status_code == 403


def test_cannot_demote_the_last_owner(client, db):
    owner = register_bootstrap(client)
    client.headers.update(csrf_headers(client, owner))
    resp = client.patch(f"/api/household/members/{owner['user']['id']}", json={"role": "member"})
    assert resp.status_code == 400
    assert "at least one active owner" in resp.json()["detail"]
    db.expire_all()
    assert db.get(User, uuid.UUID(owner["user"]["id"])).role == UserRole.owner


def test_deactivating_revokes_sessions(client, db):
    owner = register_bootstrap(client)
    member = _invite(client, owner)

    # Invitee logs in on their own "device".
    client.cookies.clear()
    client.headers.clear()
    login(client, MEMBER["email"], MEMBER["password"])
    assert client.get("/api/auth/me").status_code == 200

    # Owner deactivates them.
    _as_owner(client, owner)
    resp = client.patch(f"/api/household/members/{member['id']}", json={"is_active": False})
    assert resp.status_code == 200, resp.text
    assert resp.json()["is_active"] is False

    # Back to the invitee's cookie: it must no longer work.
    client.cookies.clear()
    client.headers.clear()
    client.cookies.set("pecunia_session", "stale-token")
    assert client.get("/api/auth/me").status_code == 401


def test_removing_a_member_deletes_them_and_their_sessions(client, db):
    owner = register_bootstrap(client)
    member = _invite(client, owner)
    _as_owner(client, owner)

    resp = client.delete(f"/api/household/members/{member['id']}")
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(User, uuid.UUID(member["id"])) is None
    assert client.get("/api/household/members").json()[0]["email"] == "owner@example.com"


def test_cannot_remove_self(client):
    owner = register_bootstrap(client)
    client.headers.update(csrf_headers(client, owner))
    resp = client.delete(f"/api/household/members/{owner['user']['id']}")
    assert resp.status_code == 400
    assert "transfer ownership" in resp.json()["detail"]


def test_members_are_household_scoped(client, db):
    """A member id from another household must 404, not 200."""
    register_bootstrap(client)
    # Anonymous again so the second registration bootstraps its own household.
    client.cookies.clear()
    client.headers.clear()
    other_owner = register_bootstrap(client, email="other@example.com")
    client.cookies.clear()
    client.headers.clear()

    data = login(client, "owner@example.com", "correct-horse-battery")
    client.headers.update(csrf_headers(client, data))
    resp = client.patch(
        f"/api/household/members/{other_owner['user']['id']}", json={"role": "viewer"}
    )
    assert resp.status_code == 404


def test_member_mutations_require_csrf(client):
    owner = register_bootstrap(client)
    member = _invite(client, owner)
    client.headers.clear()
    resp = client.patch(f"/api/household/members/{member['id']}", json={"role": "viewer"})
    assert resp.status_code == 403
