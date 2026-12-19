"""Property CRUD, mortgage linkage, equity, and total-assets analytics."""

from datetime import date, timedelta

import httpx

from app.analytics.assets import calculate_asset_summary
from app.analytics.networth import calculate_net_worth, calculate_net_worth_history
from app.models.entities import Household
from app.models.properties import Property, PropertyValuation
from app.services.properties import refresh_property, save_realty_config, upsert_valuation
from app.services.realtyapi import RealtyApiClient, RealtyConfig
from app.tests.helpers import csrf_headers, register_bootstrap


def _setup(client):
    data = register_bootstrap(client)
    client.headers.update(csrf_headers(client, data))
    return data


def _account(client, name, type_, balance):
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": type_, "current_balance": balance},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _property(client, **overrides):
    payload = {
        "name": "Home",
        "address_line1": "1 Main St",
        "city": "Springfield",
        "state": "IL",
        "postal_code": "62701",
        "market_value": 500000,
        "refresh": False,
    }
    payload.update(overrides)
    return client.post("/api/properties", json=payload)


def test_create_property_with_manual_value(client, db):
    _setup(client)
    resp = _property(client)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["address"] == "1 Main St, Springfield, IL 62701"
    assert body["market_value"] == 500000
    assert body["market_value_source"] == "manual"
    assert body["equity"] == 500000
    assert body["mortgage_account_id"] is None

    valuations = client.get(f"/api/properties/{body['id']}/valuations").json()
    assert len(valuations) == 1
    assert valuations[0]["market_value"] == 500000


def test_mortgage_link_produces_equity(client, db):
    _setup(client)
    loan = _account(client, "Home Loan", "mortgage", 400000)
    resp = _property(client, mortgage_account_id=loan["id"])
    assert resp.status_code == 201, resp.text
    body = resp.json()
    # Liabilities are stored negative; the property view reports the magnitude.
    assert body["mortgage_balance"] == 400000
    assert body["mortgage_account_name"] == "Home Loan"
    assert body["equity"] == 100000


def test_mortgage_must_be_a_loan_account(client):
    _setup(client)
    checking = _account(client, "Checking", "checking", 1000)
    resp = _property(client, mortgage_account_id=checking["id"])
    assert resp.status_code == 400
    assert "loan or mortgage" in resp.json()["detail"]


def test_account_cannot_be_mortgage_on_two_properties(client):
    _setup(client)
    loan = _account(client, "Home Loan", "loan", 250000)
    assert _property(client, mortgage_account_id=loan["id"]).status_code == 201
    second = _property(client, address_line1="2 Main St", mortgage_account_id=loan["id"])
    assert second.status_code == 400
    assert "already linked" in second.json()["detail"]


def test_patch_can_unlink_and_link_mortgage(client):
    _setup(client)
    loan = _account(client, "Home Loan", "mortgage", 300000)
    prop = _property(client).json()

    linked = client.patch(f"/api/properties/{prop['id']}", json={"mortgage_account_id": loan["id"]})
    assert linked.status_code == 200
    assert linked.json()["equity"] == 200000

    unlinked = client.patch(f"/api/properties/{prop['id']}", json={"mortgage_account_id": None})
    assert unlinked.status_code == 200
    assert unlinked.json()["mortgage_account_id"] is None
    assert unlinked.json()["equity"] == 500000


def test_properties_are_household_scoped(client, db):
    data = _setup(client)
    _property(client)
    other = Household(name="Other")
    db.add(other)
    db.flush()
    db.add(
        Property(
            household_id=other.id,
            name="Not mine",
            address_line1="9 Elsewhere",
            city="Austin",
            state="TX",
            postal_code="78701",
        )
    )
    db.commit()

    listed = client.get("/api/properties").json()
    assert [p["name"] for p in listed] == ["Home"]

    foreign = db.query(Property).filter(Property.name == "Not mine").one()
    assert client.delete(f"/api/properties/{foreign.id}").status_code == 404


def test_delete_property_removes_valuations(client, db):
    _setup(client)
    prop = _property(client).json()
    assert client.delete(f"/api/properties/{prop['id']}").status_code == 204
    assert db.query(Property).count() == 0
    assert client.get("/api/properties").json() == []


def test_asset_summary_counts_equity_not_gross_value(client, db):
    data = _setup(client)
    _account(client, "Checking", "checking", 1000)
    _account(client, "Brokerage", "brokerage", 500)
    _account(client, "401k", "retirement", 2000)
    loan = _account(client, "Home Loan", "mortgage", 400000)
    _property(client, mortgage_account_id=loan["id"])

    household = db.query(Household).one()
    result = calculate_asset_summary(db, household.id)
    metrics = result["metrics"]
    assert metrics["cash"] == 1000
    assert metrics["investments"] == 500
    assert metrics["retirement"] == 2000
    assert metrics["property_value"] == 500000
    assert metrics["property_equity"] == 100000
    # 1000 + 500 + 2000 + 100,000 equity; the mortgage is not subtracted twice.
    assert metrics["total_assets"] == 103500
    assert metrics["other_liabilities"] == 0
    assert metrics["net_worth"] == 103500

    net_worth = calculate_net_worth(db, household.id)["metrics"]
    # Gross assets + property value; the linked mortgage stays a liability once.
    assert net_worth["net_worth"] == 103500
    assert net_worth["assets"] == 503500


def test_asset_summary_reports_unlinked_property_caveat(client, db):
    _setup(client)
    _account(client, "Home Loan", "mortgage", 400000)
    _property(client)
    household = db.query(Household).one()
    result = calculate_asset_summary(db, household.id)
    assert result["metrics"]["total_assets"] == 500000
    assert any("No mortgage is linked" in caveat for caveat in result["caveats"])


def test_net_worth_flags_a_mortgage_with_no_property(client, db):
    """A loan with no property is half a balance sheet: say assets are short."""
    _setup(client)
    _account(client, "Checking", "checking", 5000)
    _account(client, "Loan# (3786)", "mortgage", 400000)
    household = db.query(Household).one()
    result = calculate_net_worth(db, household.id)
    assert result["metrics"]["assets"] == 5000
    caveat = " ".join(result["caveats"])
    assert "No property is recorded" in caveat
    assert "Loan# (3786)" in caveat
    assert "400,000" in caveat
    # The asset summary (Overview tiles) says the same thing.
    summary = calculate_asset_summary(db, household.id)
    assert summary["metrics"]["property_equity"] == 0
    assert any("No property is recorded" in c for c in summary["caveats"])

    # Adding the property clears it.
    _property(client)
    assert not any(
        "No property is recorded" in c for c in calculate_net_worth(db, household.id)["caveats"]
    )


def test_property_without_value_contributes_zero(client, db):
    _setup(client)
    _property(client, market_value=None)
    household = db.query(Household).one()
    result = calculate_asset_summary(db, household.id)
    assert result["metrics"]["total_assets"] == 0
    assert any("no market value" in caveat for caveat in result["caveats"])


def test_realty_key_is_write_only(client):
    _setup(client)
    resp = client.put("/api/realty/config", json={"api_key": "ra_live_1234567890"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {
        "configured": True,
        "api_key_present": True,
        "zillow_base_url": "https://zillow.realtyapi.io",
        "redfin_base_url": "https://redfin.realtyapi.io",
        "usable_for_valuation": True,
    }
    assert "ra_live_1234567890" not in resp.text

    cleared = client.put("/api/realty/config", json={"api_key": ""})
    assert cleared.json()["api_key_present"] is False

    client.put("/api/realty/config", json={"api_key": "ra_live_1234567890"})
    assert client.delete("/api/realty/config").status_code == 200
    assert client.get("/api/realty/config").json()["configured"] is False


def test_refresh_property_records_dated_valuation(client, db):
    _setup(client)
    _property(client, market_value=None)
    stored = db.query(Property).one()
    household = db.query(Household).one()

    save_realty_config(household, RealtyConfig(api_key="ra_live_1234567890"))
    db.commit()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/pro/byaddress"
        assert request.headers["x-realtyapi-key"] == "ra_live_1234567890"
        return httpx.Response(
            200,
            json={
                "zpid": "12345678",
                "zestimate": 525000,
                "zestimateDate": "2026-06-01",
                "address": {"full": "1 Main St, Springfield, IL 62701"},
            },
        )

    fake = RealtyApiClient(
        RealtyConfig(api_key="ra_live_1234567890"),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    refresh_property(db, stored, client=fake)
    db.refresh(stored)
    assert float(stored.market_value) == 525000
    assert stored.market_value_source == "zillow"
    assert stored.market_value_as_of == date(2026, 6, 1)
    assert stored.last_sync_error is None

    refreshed = client.get("/api/properties").json()[0]
    assert refreshed["market_value"] == 525000
    assert refreshed["equity"] == 525000


def test_history_includes_total_assets_and_property_equity(client, db):
    _setup(client)
    _account(client, "Checking", "checking", 1000)
    loan = _account(client, "Home Loan", "mortgage", 400000)
    prop = _property(client, mortgage_account_id=loan["id"]).json()
    household = db.query(Household).one()

    # Move today's valuation to a fixed date inside the chart window.
    valuation = db.query(PropertyValuation).one()
    db.delete(valuation)
    upsert_valuation(
        db,
        db.query(Property).one(),
        value=500000,
        source="manual",
        as_of=date.today() - timedelta(days=10),
    )
    db.commit()

    history = calculate_net_worth_history(
        db,
        household.id,
        start_date=date.today() - timedelta(days=30),
        end_date=date.today(),
        interval="weekly",
    )
    last = history["metrics"]["series"][-1]
    assert last["property_value"] == 500000
    assert last["property_equity"] == 100000
    assert last["total_assets"] >= 100000
    assert last["total_properties"] == 1
    assert last["covered_properties"] == 1
