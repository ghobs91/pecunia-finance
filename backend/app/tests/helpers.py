"""Shared helpers for API tests."""

from fastapi.testclient import TestClient


def register_bootstrap(
    client: TestClient,
    email: str = "owner@example.com",
    password: str = "correct-horse-battery",
) -> dict:
    resp = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": password,
            "display_name": "Test Owner",
            "household_name": "Test Household",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def login(client: TestClient, email: str, password: str) -> dict:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def csrf_headers(client: TestClient, data: dict) -> dict:
    return {"X-CSRF-Token": data["csrf_token"]}
