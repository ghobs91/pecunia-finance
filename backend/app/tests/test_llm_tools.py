"""LLM tool gateway: registry integrity, execution, audit logging, mock chat."""

import pytest
from sqlalchemy import select

from app.config import settings
from app.llm.tools import TOOL_REGISTRY, execute_tool, ollama_tool_definitions, resolve_date_range
from app.models.entities import Household, User
from app.models.llm import LlmToolAuditLog


def test_tool_registry_matches_spec():
    required = {
        "get_household_overview", "get_cash_flow_summary", "get_spending_by_category",
        "get_spending_by_merchant", "get_category_changes", "get_top_transactions",
        "get_recurring_expenses", "get_cash_reserve_status", "get_cash_allocation_summary",
        "get_net_worth_history", "get_asset_allocation", "get_allocation_drift",
        "get_financial_goals", "get_data_quality_status",
    }
    assert required <= set(TOOL_REGISTRY)
    names = [t["function"]["name"] for t in ollama_tool_definitions()]
    assert required <= set(names)


def test_resolve_date_range_presets():
    start, end = resolve_date_range("this_month")
    assert start.day == 1
    start2, end2 = resolve_date_range({"preset": "last_12_months"})
    assert (end2.year * 12 + end2.month) - (start2.year * 12 + start2.month) == 11
    s3, e3 = resolve_date_range({"start": "2026-01-01", "end": "2026-01-31"})
    assert (s3.isoformat(), e3.isoformat()) == ("2026-01-01", "2026-01-31")


def test_execute_tool_returns_deterministic_envelope_and_audits(seeded_db):
    db = seeded_db
    hh = db.scalar(select(Household))
    user = db.scalar(select(User))

    out = execute_tool(
        db,
        tool_name="get_cash_flow_summary",
        arguments={"date_range": {"preset": "last_3_months"}},
        household_id=hh.id,
        user_id=user.id,
    )
    assert out["calculation"] == "calculate_cash_flow"
    assert out["metrics"]["income"] is not None
    assert out["date_range"]["start"]

    audit = db.scalar(select(LlmToolAuditLog))
    assert audit is not None
    assert audit.tool_name == "get_cash_flow_summary"
    assert audit.is_error is False
    assert audit.tool_output_summary


def test_execute_tool_unknown_name_raises(seeded_db):
    db = seeded_db
    hh = db.scalar(select(Household))
    user = db.scalar(select(User))
    with pytest.raises(KeyError):
        execute_tool(db, tool_name="drop_all_tables", arguments={},
                     household_id=hh.id, user_id=user.id)


def _login_seeded(client):
    resp = client.post("/api/auth/login", json={
        "email": settings.demo_user_email,
        "password": settings.demo_user_password,
    })
    assert resp.status_code == 200, resp.text
    return {"X-CSRF-Token": resp.json()["csrf_token"]}


def test_chat_endpoint_returns_reply_and_persists(client, seeded_db):
    headers = _login_seeded(client)
    client.headers.update(headers)
    resp = client.post("/api/llm/chat", json={
        "message": "How much did we spend in the last 3 months?"
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["conversation_id"]
    assert body["reply"]

    msgs = client.get(f"/api/llm/conversations/{body['conversation_id']}/messages")
    assert msgs.status_code == 200
    roles = [m["role"] for m in msgs.json()]
    assert roles[0] == "user"
    assert roles[-1] == "assistant"


def test_financial_brief_returns_deterministic_bundle(client, seeded_db):
    headers = _login_seeded(client)
    client.headers.update(headers)
    resp = client.post("/api/llm/brief", json={"date_range": {"preset": "last_3_months"}})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    bundle = body["deterministic_bundle"]
    assert bundle["cash_flow"]["metrics"]["income"] is not None
    assert bundle["net_worth"]["metrics"]["net_worth"] is not None
    assert body["narrative"]
    assert body["report_id"]

    # Report persisted and retrievable.
    reports = client.get("/api/llm/reports").json()
    assert len(reports) == 1
    assert reports[0]["id"] == body["report_id"]


def test_audit_log_endpoint(client, seeded_db):

    db = seeded_db
    hh = db.scalar(select(Household))
    user = db.scalar(select(User))
    execute_tool(db, tool_name="get_data_quality_status", arguments={},
                 household_id=hh.id, user_id=user.id)

    headers = _login_seeded(client)
    client.headers.update(headers)
    resp = client.get("/api/llm/audit-log")
    assert resp.status_code == 200
    assert any(row["tool_name"] == "get_data_quality_status" for row in resp.json())
