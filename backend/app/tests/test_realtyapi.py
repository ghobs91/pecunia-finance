"""RealtyAPI client behaviour: extraction, fallback, and error mapping."""

from datetime import date

import httpx
import pytest

from app.services.realtyapi import (
    MarketValue,
    RealtyApiAuthError,
    RealtyApiClient,
    RealtyApiError,
    RealtyConfig,
    _parse_date,
    _walk,
)


def _client(handler, key: str = "ra_live_1234567890") -> RealtyApiClient:
    return RealtyApiClient(
        RealtyConfig(api_key=key),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def test_missing_key_fails_before_any_request():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - must not run
        calls.append(request)
        return httpx.Response(200, json={})

    client = _client(handler, key="")
    assert client._config.usable_for_valuation is False
    with pytest.raises(RealtyApiAuthError) as exc:
        client.market_value(address="1 Main St, Springfield, IL 62701")
    assert "Settings → Property" in str(exc.value)
    assert calls == []


def test_whitespace_in_key_is_rejected():
    config = RealtyConfig(api_key="ra live key")
    assert config.validation_problem() is not None
    assert "unbroken" in (config.validation_problem() or "")


def test_zillow_lookup_uses_header_and_address_param():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["host"] = request.url.host
        seen["address"] = request.url.params.get("propertyaddress", "")
        seen["key"] = request.headers.get("x-realtyapi-key", "")
        return httpx.Response(
            200,
            json={
                "zpid": "998877",
                "zestimate": 612500,
                "zestimateDate": "2026-05-01",
                "address": {"full": "1 Main St, Springfield, IL 62701"},
            },
        )

    result = _client(handler).market_value(address="1 Main St, Springfield, IL 62701")
    assert result == MarketValue(
        value=612500,
        source="zillow",
        as_of=date(2026, 5, 1),
        matched_address="1 Main St, Springfield, IL 62701",
        external_id="998877",
        details={"provider": "zillow"},
    )
    assert seen == {
        "path": "/pro/byaddress",
        "host": "zillow.realtyapi.io",
        "address": "1 Main St, Springfield, IL 62701",
        "key": "ra_live_1234567890",
    }
    assert "access_token" not in str(seen)


def test_falls_back_to_redfin_details_and_avm():
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(f"{request.url.host}{request.url.path}")
        if request.url.host == "zillow.realtyapi.io":
            return httpx.Response(404, json={"message": "not found"})
        if request.url.path == "/detailsbyaddress":
            return httpx.Response(
                200,
                json={
                    "propertyId": 445566,
                    "listingId": 778899,
                    "address": "1 Main St, Springfield, IL 62701",
                },
            )
        assert request.url.path == "/avm"
        assert request.url.params["property_id"] == "445566"
        assert request.url.params["listing_id"] == "778899"
        return httpx.Response(200, json={"data": {"avm": 495000, "date": "2026-07-04"}})

    result = _client(handler).market_value(address="1 Main St, Springfield, IL 62701")
    assert result.value == 495000
    assert result.source == "redfin"
    assert result.as_of == date(2026, 7, 4)
    assert result.external_id == "445566"
    assert paths == [
        "zillow.realtyapi.io/pro/byaddress",
        "redfin.realtyapi.io/detailsbyaddress",
        "redfin.realtyapi.io/avm",
    ]


def test_rent_zestimate_is_not_mistaken_for_market_value():
    estimate, _, _ = _walk({"rentZestimate": 2500, "rentZestimateLow": 2400})
    assert estimate is None


def test_estimate_wrapped_in_an_object_is_unwrapped():
    assert _walk({"zestimate": {"value": 512000, "currency": "USD"}})[0] == 512000


def test_nested_estimate_is_found_but_arbitrary_numbers_are_not():
    assert _walk({"data": {"homeValues": {"zestimate": 350000}}})[0] == 350000
    assert _walk({"data": {"price": 350000}})[0] is None


def test_rejected_key_is_an_auth_error_with_actionable_copy():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Invalid API key"})

    with pytest.raises(RealtyApiAuthError) as exc:
        _client(handler).market_value(address="1 Main St, Springfield, IL 62701")
    assert "Settings → Property" in str(exc.value)
    assert "ra_live_1234567890" not in str(exc.value)


def test_exhausted_credits_are_reported_clearly():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"message": "quota exceeded"})

    with pytest.raises(RealtyApiError) as exc:
        _client(handler).market_value(address="1 Main St, Springfield, IL 62701")
    assert "HTTP 402" in str(exc.value)
    assert "may be invalid or out of credits" in str(exc.value)
    assert "manual property values still work" in str(exc.value)


def test_rejected_key_outranks_a_payment_error_from_the_other_portal():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "zillow.realtyapi.io":
            return httpx.Response(402, json={"message": "payment required"})
        return httpx.Response(401, json={"message": "invalid key"})

    with pytest.raises(RealtyApiAuthError) as exc:
        _client(handler).market_value(address="1 Main St, Springfield, IL 62701")
    assert "rejected the key" in str(exc.value)
    assert "credits" not in str(exc.value)


def test_no_record_anywhere_asks_for_a_manual_value():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/detailsbyaddress":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={})

    with pytest.raises(RealtyApiError) as exc:
        _client(handler).market_value(address="1 Nowhere Ln, Springfield, IL 62701")
    assert "Neither Zillow nor Redfin" in str(exc.value)


def test_access_report_marks_each_portal():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "redfin.realtyapi.io":
            return httpx.Response(402, json={"message": "no credits"})
        return httpx.Response(200, json={"results": []})

    report = _client(handler).access_report()
    by_provider = {entry.provider: entry for entry in report}
    assert by_provider["Zillow"].ok is True
    assert by_provider["Redfin"].ok is False
    assert "credits" in (by_provider["Redfin"].message or "")


def test_access_report_without_key_returns_single_problem_entry():
    report = RealtyApiClient(RealtyConfig()).access_report()
    assert len(report) == 1
    assert report[0].ok is False
    assert "RealtyAPI key" in (report[0].message or "")


def test_date_parsing_variants():
    assert _parse_date("2026-06-01") == date(2026, 6, 1)
    assert _parse_date("06/01/2026") == date(2026, 6, 1)
    assert _parse_date("2026") == date(2026, 1, 1)
    assert _parse_date(1717200000000) == date(2024, 6, 1)  # 2024-06-01 UTC
    assert _parse_date(None) is None
    assert _parse_date("not a date") is None
