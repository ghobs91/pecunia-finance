"""Advisor: savings opportunities, allocation plan, profile API, and report."""

import pytest
from sqlalchemy import select

from app.analytics import build_allocation_plan, identify_savings_opportunities
from app.analytics.base import AnalyticsError
from app.llm.tools import TOOL_REGISTRY, ollama_tool_definitions
from app.models.accounts import FinancialAccount
from app.models.entities import Household, User
from app.models.llm import AnalysisReport
from app.services.household_profile import get_profile, upsert_profile
from app.tests.helpers import csrf_headers, login, register_bootstrap


def _household(db) -> Household:
    return db.scalar(select(Household))


def test_savings_opportunities_do_not_double_count(seeded_db):
    db = seeded_db
    result = identify_savings_opportunities(db, _household(db).id)
    metrics = result["metrics"]

    assert result["name"] == "identify_savings_opportunities"
    assert metrics["months_observed"] == 12
    assert metrics["opportunity_count"] == len(metrics["opportunities"])
    assert metrics["potential_annual_conservative"] <= metrics["potential_annual_full"]

    kinds = {row["kind"] for row in metrics["opportunities"]}
    assert "subscription_review" in kinds
    assert "spending_growth" in kinds

    counted = sum(
        r["potential_annual"] for r in metrics["opportunities"] if r["counted_toward_total"]
    )
    assert counted == pytest.approx(metrics["potential_annual_conservative"], abs=0.01)
    by_kind = sum(row["potential_annual"] for row in metrics["by_kind"])
    assert by_kind == pytest.approx(metrics["potential_annual_conservative"], abs=0.01)

    for row in metrics["opportunities"]:
        assert row["evidence"], row["id"]
        assert row["scenario"]
        assert row["potential_annual"] >= 0


def test_allocation_plan_requires_age(db):
    db.add(Household(name="No profile"))
    db.commit()
    household = db.scalar(select(Household))
    upsert_profile(db, household.id, {"retirement_age": 65})

    with pytest.raises(AnalyticsError, match="birth year"):
        build_allocation_plan(db, household.id)


def test_allocation_plan_from_seeded_profile(seeded_db):
    db = seeded_db
    household = _household(db)
    plan = build_allocation_plan(db, household.id)
    metrics = plan["metrics"]

    assert metrics["risk"]["target_volatility"] > 0
    assert metrics["cash"]["checking_target"] == pytest.approx(
        metrics["profile"]["monthly_essential"] * metrics["profile"]["checking_buffer_months"],
        abs=1,
    )
    assert metrics["projection"]["deterministic_real_at_horizon"] > metrics["projection"]["initial"]
    boot = metrics["projection"]["bootstrap_real"]
    assert boot["p10"] < boot["p50"] < boot["p90"]

    buckets = {row["key"]: row for row in metrics["target_allocation"]["buckets"]}
    assert set(buckets) == {
        "checking",
        "high_yield_savings",
        "taxable_index",
        "retirement",
    }
    assert buckets["checking"]["target"] == pytest.approx(
        metrics["cash"]["checking_target"], abs=0.01
    )
    assert buckets["high_yield_savings"]["target"] == pytest.approx(
        metrics["cash"]["savings_target"], abs=0.01
    )
    assert buckets["taxable_index"]["target"] == pytest.approx(
        buckets["taxable_index"]["current"] + metrics["cash"]["deployable_now"], abs=0.01
    )
    assert buckets["retirement"]["current"] == pytest.approx(0.0, abs=0.01)
    assert buckets["retirement"]["target"] == pytest.approx(0.0, abs=0.01)
    for row in buckets.values():
        assert row["change"] == pytest.approx(row["target"] - row["current"], abs=0.01)
    assert sum(row["target_share"] for row in buckets.values()) == pytest.approx(1.0, abs=0.01)

    # The stock/bond weights are a projection input, not an exposed recommendation.
    assert "recommended_weights" not in metrics
    assert "frontier" not in metrics
    assert "weights" not in metrics["risk"]
    assert any("No retirement accounts" in warning for warning in metrics["warnings"])
    assert plan["caveats"]


def test_account_allocation_keeps_retirement_and_assigns_idle_cash(seeded_db):
    db = seeded_db
    household = _household(db)
    db.add(
        FinancialAccount(
            household_id=household.id,
            name="Rollover IRA",
            type="retirement",
            current_balance=103264.84,
        )
    )
    db.commit()

    plan = build_allocation_plan(db, household.id)
    metrics = plan["metrics"]
    buckets = {row["key"]: row for row in metrics["target_allocation"]["buckets"]}

    assert buckets["retirement"]["current"] == pytest.approx(103264.84, abs=0.01)
    assert buckets["retirement"]["target"] == pytest.approx(103264.84, abs=0.01)
    assert buckets["retirement"]["change"] == pytest.approx(0.0, abs=0.01)
    assert buckets["taxable_index"]["change"] == pytest.approx(
        metrics["cash"]["deployable_now"], abs=0.01
    )
    assert sum(row["target_share"] for row in buckets.values()) == pytest.approx(1.0, abs=0.01)
    assert not any("No retirement accounts" in warning for warning in metrics["warnings"])


def test_allocation_plan_rejects_a_profile_without_income(db):
    db.add(Household(name="Empty"))
    db.commit()
    household = db.scalar(select(Household))
    upsert_profile(db, household.id, {"birth_year": 1990})
    with pytest.raises(AnalyticsError):
        build_allocation_plan(db, household.id)


def test_advisor_tools_are_registered():
    for name in ("get_household_profile", "get_savings_opportunities", "get_allocation_plan"):
        assert name in TOOL_REGISTRY
    names = [t["function"]["name"] for t in ollama_tool_definitions()]
    assert "get_allocation_plan" in names


def test_profile_api_round_trip(seeded_db, client):
    data = login(client, "demo@pecunia.home", "pecunia-demo-password")
    headers = csrf_headers(client, data)

    resp = client.put(
        "/api/advisor/profile",
        json={"birth_year": 1987, "retirement_age": 65, "risk_tolerance": "moderate"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["profile"]["birth_year"] == 1987
    assert body["derived"]["age"] >= 38
    assert body["derived"]["years_to_retirement"] > 0

    resp = client.get("/api/advisor/savings-opportunities")
    assert resp.status_code == 200
    assert resp.json()["metrics"]["potential_annual_conservative"] > 0

    resp = client.get("/api/advisor/allocation-plan")
    assert resp.status_code == 200, resp.text
    assert resp.json()["metrics"]["target_allocation"]["buckets"]


def test_allocation_plan_api_explains_missing_profile(client):
    register_bootstrap(client)
    resp = client.get("/api/advisor/allocation-plan")
    assert resp.status_code == 422
    assert "birth year" in resp.json()["detail"].lower()


def test_advisor_report_persists_narrative(seeded_db, client):
    db = seeded_db
    data = login(client, "demo@pecunia.home", "pecunia-demo-password")
    client.put(
        "/api/advisor/profile",
        json={"birth_year": 1987},
        headers=csrf_headers(client, data),
    )
    household = db.scalar(select(Household))
    assert get_profile(db, household.id) is not None

    resp = client.post(
        "/api/advisor/report", json={"focus": "both"}, headers=csrf_headers(client, data)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["llm_available"] is True  # mock mode answers deterministically
    assert body["narrative"].startswith("[mock-llm]")
    assert body["deterministic_bundle"]["spending"]["metrics"]["opportunity_count"] > 0
    assert body["deterministic_bundle"]["allocation"]["metrics"]["target_allocation"]["buckets"]

    report = db.scalar(select(AnalysisReport).where(AnalysisReport.report_type == "advisor"))
    assert report is not None
    assert report.created_by_id is not None

    listing = client.get("/api/advisor/reports")
    assert listing.status_code == 200
    assert len(listing.json()) == 1


def test_advisor_report_keeps_the_bundle_when_the_model_answers_empty(seeded_db, monkeypatch):
    import asyncio

    from app.llm import service as llm_service

    class EmptyClient:
        async def chat_with_tools(self, **kwargs):
            return {"content": "", "tool_calls_made": []}

    monkeypatch.setattr(llm_service, "get_llm_client", lambda db=None: EmptyClient())
    db = seeded_db
    household = db.scalar(select(Household))
    user = db.scalar(select(User))
    upsert_profile(db, household.id, {"birth_year": 1987})

    result = asyncio.run(
        llm_service.generate_advisor_report(
            db, household_id=household.id, user=user, persist_report=False
        )
    )

    assert result["llm_available"] is True
    assert "returned an empty answer" in result["narrative"]
    assert result["deterministic_bundle"]["allocation"]["metrics"]["target_allocation"]["buckets"]


def test_fund_labels_round_trip(seeded_db, client):
    data = login(client, "demo@pecunia.home", "pecunia-demo-password")
    headers = csrf_headers(client, data)

    listed = client.get("/api/advisor/fund-labels")
    assert listed.status_code == 200
    assert listed.json()["sleeves"] == ["us_equity", "intl_equity", "bonds", "cash"]

    saved = client.put(
        "/api/advisor/fund-labels",
        json={"asset_class": "us_equity", "label": "  VTSAX  ", "notes": "401(k)"},
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["labels"]["us_equity"] == {"label": "VTSAX", "notes": "401(k)"}

    bad = client.put(
        "/api/advisor/fund-labels",
        json={"asset_class": "crypto", "label": "BTC"},
        headers=headers,
    )
    assert bad.status_code == 422  # schema restricts the sleeve

    removed = client.delete("/api/advisor/fund-labels/us_equity", headers=headers)
    assert removed.status_code == 200
    assert "us_equity" not in removed.json()["labels"]
    assert client.delete("/api/advisor/fund-labels/us_equity", headers=headers).status_code == 404


def test_tax_break_catalog_is_complete_and_rules_resolve():
    from app.analytics.tax_breaks import (
        RULES,
        identify_tax_break_opportunities,  # noqa: F401  (import smoke test)
        load_tax_break_catalog,
    )

    catalog = load_tax_break_catalog()
    assert len(catalog.items) == 386
    assert catalog.year == 2026
    assert catalog.updated == "2026-12-06"
    assert len(catalog.sections) >= 10

    item = catalog.items["401k-contribution-limit"]
    assert item.irc == "IRC 402(g)"
    assert item.deadline == "Dec 31"
    assert item.url.endswith("/401k-contribution-limit.md")
    assert item.max_savings == 9065
    assert item.section == "A full-time job"

    empty_irc = catalog.items["asset-location"]
    assert empty_irc.irc == ""

    missing = sorted({entry.slug for entry in RULES} - set(catalog.items))
    assert missing == []


def test_tax_break_matching_is_deterministic_and_evidence_backed(seeded_db):
    from app.analytics.tax_breaks import (
        build_tax_facts,
        identify_tax_break_opportunities,
        load_tax_break_catalog,
        match_tax_breaks,
    )

    db = seeded_db
    household = _household(db)
    facts = build_tax_facts(db, household.id, tax_year=2026)
    catalog = load_tax_break_catalog()
    candidates = match_tax_breaks(facts, catalog)

    assert facts.dependents == 1
    assert facts.annual_income > 0
    assert facts.brokerage_balance > 0

    slugs = [c.item.slug for c in candidates]
    assert len(slugs) == len(set(slugs))
    assert "child-tax-credit" in slugs
    assert "tax-loss-harvesting" in slugs
    assert "0-percent-capital-gains" in slugs
    # No self-employment income is categorized in the seed.
    assert "qbi-deduction" not in slugs
    for candidate in candidates:
        assert candidate.why, candidate.item.slug
        assert candidate.tier in {"high", "medium", "review"}

    first = identify_tax_break_opportunities(db, household.id, tax_year=2026)
    second = identify_tax_break_opportunities(db, household.id, tax_year=2026)
    assert first["metrics"]["opportunities"] == second["metrics"]["opportunities"]
    assert first["metrics"]["catalog"]["count"] == 386


def test_tax_break_api_and_tax_report_focus(seeded_db, client):
    data = login(client, "demo@pecunia.home", "pecunia-demo-password")

    resp = client.get("/api/advisor/tax-breaks")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "identify_tax_break_opportunities"
    assert body["date_range"]["start"].endswith("-01-01")
    assert body["metrics"]["catalog"]["count"] == 386
    assert body["metrics"]["counts"]["total"] == len(body["metrics"]["opportunities"])
    assert body["metrics"]["counts"]["high"] >= 1
    assert any(o["id"] == "child-tax-credit" for o in body["metrics"]["opportunities"])
    assert body["caveats"]

    report = client.post(
        "/api/advisor/report", json={"focus": "tax"}, headers=csrf_headers(client, data)
    )
    assert report.status_code == 200, report.text
    report_body = report.json()
    assert report_body["deterministic_bundle"]["tax"]["metrics"]["catalog"]["count"] == 386
    assert "spending" not in report_body["deterministic_bundle"]
    assert "allocation" not in report_body["deterministic_bundle"]

    full = client.post(
        "/api/advisor/report", json={"focus": "all"}, headers=csrf_headers(client, data)
    )
    assert full.status_code == 200, full.text
    bundle = full.json()["deterministic_bundle"]
    assert {"spending", "allocation", "tax"} <= set(bundle)


def test_tax_break_tool_is_registered_and_returns_matches(seeded_db):
    from app.analytics.tax_breaks import identify_tax_break_opportunities
    from app.llm.tools import TOOL_REGISTRY, ollama_tool_definitions

    assert "get_tax_break_opportunities" in TOOL_REGISTRY
    names = [t["function"]["name"] for t in ollama_tool_definitions()]
    assert "get_tax_break_opportunities" in names

    db = seeded_db
    household = db.scalar(select(Household))
    expected = identify_tax_break_opportunities(db, household.id)["metrics"]["counts"]
    from app.llm.tools import execute_tool

    user = db.scalar(select(User))
    result = execute_tool(
        db,
        household_id=household.id,
        user_id=user.id,
        conversation_id=None,
        tool_name="get_tax_break_opportunities",
        arguments={"tax_year": 2026},
    )
    assert result["metrics"]["counts"] == expected


def test_tax_break_plan_updates_totals_and_disables_exclusive_breaks(seeded_db, client):
    data = login(client, "demo@pecunia.home", "pecunia-demo-password")
    headers = csrf_headers(client, data)

    empty = client.post("/api/advisor/tax-breaks/plan", json={"selected": []}, headers=headers)
    assert empty.status_code == 200, empty.text
    plan = empty.json()
    assert plan["filing_status"] in {"single", "mfj"}
    assert plan["items"]["child-tax-credit"]["estimated_savings"] > 0
    assert plan["total_savings"] == 0

    one = client.post(
        "/api/advisor/tax-breaks/plan",
        json={"selected": ["child-tax-credit"]},
        headers=headers,
    )
    assert one.status_code == 200, one.text
    one_plan = one.json()
    assert one_plan["total_savings"] > 0
    assert one_plan["items"]["child-tax-credit"]["selected"] is True
    assert one_plan["items"]["credit-for-other-dependents"]["disabled"] is True
    assert "Cannot combine" in one_plan["items"]["credit-for-other-dependents"]["disabled_reason"]

    both = client.post(
        "/api/advisor/tax-breaks/plan",
        json={"selected": ["child-tax-credit", "credit-for-other-dependents"]},
        headers=headers,
    )
    assert both.status_code == 200, both.text
    both_plan = both.json()
    assert both_plan["items"]["credit-for-other-dependents"]["selected"] is False
    assert both_plan["selected"] == ["child-tax-credit"]
    assert both_plan["total_savings"] == one_plan["total_savings"]


def test_tax_break_dismiss_and_restore(seeded_db, client):
    data = login(client, "demo@pecunia.home", "pecunia-demo-password")
    headers = csrf_headers(client, data)

    before = client.get("/api/advisor/tax-breaks").json()["metrics"]
    dismissed = client.post("/api/advisor/tax-breaks/child-tax-credit/dismiss", headers=headers)
    assert dismissed.status_code == 204
    assert dismissed.content == b""

    after = client.get("/api/advisor/tax-breaks").json()["metrics"]
    ctc = next(o for o in after["opportunities"] if o["id"] == "child-tax-credit")
    assert ctc["dismissed"] is True
    assert after["counts"]["total"] == before["counts"]["total"] - 1
    assert after["counts"]["dismissed"] == before["counts"]["dismissed"] + 1

    plan = client.post(
        "/api/advisor/tax-breaks/plan",
        json={"selected": ["child-tax-credit"]},
        headers=headers,
    ).json()
    assert plan["selected"] == []
    assert plan["items"]["child-tax-credit"]["disabled"] is True

    restored = client.delete("/api/advisor/tax-breaks/child-tax-credit/dismiss", headers=headers)
    assert restored.status_code == 204
    final = client.get("/api/advisor/tax-breaks").json()["metrics"]
    ctc = next(o for o in final["opportunities"] if o["id"] == "child-tax-credit")
    assert ctc["dismissed"] is False
    assert final["counts"]["total"] == before["counts"]["total"]

    unknown = client.post("/api/advisor/tax-breaks/not-a-real-slug/dismiss", headers=headers)
    assert unknown.status_code == 404
