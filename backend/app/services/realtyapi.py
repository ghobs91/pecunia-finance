"""RealtyAPI client for property market values.

RealtyAPI (https://www.realtyapi.io) exposes each property portal on its own
subdomain and authenticates with a single ``x-realtyapi-key`` header. We use:

* Zillow ``/pro/byaddress`` — one call, address in, Zestimate out.
* Redfin ``/detailsbyaddress`` + ``/avm`` — fallback when Zillow has no record.

Response shapes are documented only loosely (the OpenAPI specs declare an empty
schema), so extraction walks a bounded set of known containers and accepts only
explicit estimate keys. Nothing here guesses from an arbitrary number.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

import httpx

DEFAULT_ZILLOW_BASE = "https://zillow.realtyapi.io"
DEFAULT_REDFIN_BASE = "https://redfin.realtyapi.io"
REQUEST_TIMEOUT = 25.0

# Keys that unambiguously mean "this is the estimate". Rent fields are excluded
# on purpose: a rent Zestimate is not the home's market value.
_ESTIMATE_KEYS = {
    "zestimate",
    "zestimatevalue",
    "avm",
    "avmvalue",
    "redfinestimate",
    "redfinestimatevalue",
    "estimate",
    "estimatedvalue",
    "predictedvalue",
}
_DATE_KEYS = {"zestimatedate", "date", "lastupdated", "updated", "asof", "valuedate"}
_CONTAINER_KEYS = (
    "data",
    "result",
    "results",
    "property",
    "properties",
    "home",
    "homes",
    "details",
    "homevalues",
    "propertydetails",
    "avm",
    "estimate",
    "estimates",
)


class RealtyApiError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class RealtyApiAuthError(RealtyApiError):
    """The key was rejected or missing."""


@dataclass(frozen=True)
class RealtyConfig:
    api_key: str | None = None
    zillow_base_url: str = DEFAULT_ZILLOW_BASE
    redfin_base_url: str = DEFAULT_REDFIN_BASE

    @property
    def has_key(self) -> bool:
        return bool((self.api_key or "").strip())

    @property
    def usable_for_valuation(self) -> bool:
        return self.validation_problem() is None

    def to_dict(self) -> dict[str, str]:
        payload: dict[str, str] = {}
        if self.api_key:
            payload["api_key"] = self.api_key
        if self.zillow_base_url and self.zillow_base_url != DEFAULT_ZILLOW_BASE:
            payload["zillow_base_url"] = self.zillow_base_url
        if self.redfin_base_url and self.redfin_base_url != DEFAULT_REDFIN_BASE:
            payload["redfin_base_url"] = self.redfin_base_url
        return payload

    def validation_problem(self) -> str | None:
        key = (self.api_key or "").strip()
        if not key:
            return (
                "Add your RealtyAPI key in Settings → Property. Create one at "
                "https://www.realtyapi.io — the key is sent as the x-realtyapi-key header."
            )
        if len(key) < 8 or any(ch.isspace() for ch in key):
            return (
                "That does not look like a RealtyAPI key (it should be one unbroken "
                "string from https://www.realtyapi.io/dashboard)."
            )
        return None


@dataclass(frozen=True)
class MarketValue:
    value: float
    source: str
    as_of: date
    matched_address: str | None = None
    external_id: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderAccess:
    provider: str
    path: str
    ok: bool
    status_code: int | None = None
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "path": self.path,
            "ok": self.ok,
            "status_code": self.status_code,
            "message": self.message,
        }


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if float(value) > 0 else None
    if isinstance(value, str):
        cleaned = value.replace("$", "").replace(",", "").strip()
        try:
            parsed = float(cleaned)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


def _parse_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 10_000_000_000 else value
        try:
            # Provider timestamps are UTC; using the host locale would shift the
            # date by a day for values near midnight.
            return datetime.fromtimestamp(seconds, tz=timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit() and len(text) == 4:
            return date(int(text), 1, 1)
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
        except ValueError:
            pass
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%m/%d/%y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    return None


def _normalized(key: str) -> str:
    return key.replace("_", "").replace("-", "").replace(" ", "").lower()


def _walk(payload: Any, depth: int = 0) -> tuple[float | None, Any, Any]:
    """Return (estimate, raw_date, raw_address) from known containers only."""
    if depth > 4 or not isinstance(payload, dict):
        return None, None, None
    estimate: float | None = None
    raw_date: Any = None
    raw_address: Any = None
    for key, value in payload.items():
        norm = _normalized(key)
        if "rent" in norm:
            continue
        if norm in _ESTIMATE_KEYS:
            parsed = _number(value)
            if parsed is None and isinstance(value, dict):
                # Some portals nest the number: {"zestimate": {"value": 512000}}
                parsed = _number(value.get("value") or value.get("amount") or value.get("price"))
            if parsed is not None:
                estimate = parsed
        elif norm in _DATE_KEYS and raw_date is None:
            raw_date = value
        elif norm in {"address", "fulladdress", "formattedaddress"} and raw_address is None:
            raw_address = value
    if estimate is not None:
        return estimate, raw_date, raw_address
    for key, value in payload.items():
        if _normalized(key) in _CONTAINER_KEYS:
            found, found_date, found_address = _walk(value, depth + 1)
            if found is not None:
                return found, found_date or raw_date, found_address or raw_address
    return None, raw_date, raw_address


def _address_text(raw: Any) -> str | None:
    if isinstance(raw, str):
        return raw.strip() or None
    if isinstance(raw, dict):
        return str(
            raw.get("full")
            or raw.get("formatted")
            or raw.get("line")
            or raw.get("streetAddress")
            or ""
        ).strip() or None
    return None


def _identifier(payload: Any, names: set[str], depth: int = 0) -> str | None:
    if depth > 4 or not isinstance(payload, dict):
        return None
    for key, value in payload.items():
        if _normalized(key) in names and isinstance(value, (str, int)):
            text = str(value).strip()
            if text:
                return text
    for key, value in payload.items():
        if _normalized(key) in _CONTAINER_KEYS:
            found = _identifier(value, names, depth + 1)
            if found:
                return found
    return None


class RealtyApiClient:
    def __init__(
        self,
        config: RealtyConfig,
        *,
        client: httpx.Client | None = None,
        timeout: float = REQUEST_TIMEOUT,
    ) -> None:
        self._config = config
        self._zillow = (config.zillow_base_url or DEFAULT_ZILLOW_BASE).rstrip("/")
        self._redfin = (config.redfin_base_url or DEFAULT_REDFIN_BASE).rstrip("/")
        self._client = client or httpx.Client(timeout=timeout)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> RealtyApiClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # -- transport ---------------------------------------------------------
    def _request(self, base: str, path: str, params: dict[str, Any]) -> httpx.Response:
        problem = self._config.validation_problem()
        if problem:
            raise RealtyApiAuthError(problem)
        headers = {
            "x-realtyapi-key": (self._config.api_key or "").strip(),
            "Accept": "application/json",
        }
        try:
            return self._client.get(f"{base}/{path.lstrip('/')}", params=params, headers=headers)
        except httpx.HTTPError as err:
            raise RealtyApiError(
                "Could not reach RealtyAPI. Check the server's outbound network and try again."
            ) from err

    def _get(self, base: str, path: str, params: dict[str, Any]) -> dict[str, Any] | None:
        response = self._request(base, path, params)
        if response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            raise RealtyApiAuthError(
                "RealtyAPI rejected the key. Copy the API key from "
                "https://www.realtyapi.io/dashboard into Settings → Property.",
                status_code=response.status_code,
            )
        if response.status_code == 402:
            # An unknown key and an exhausted key both come back as 402 here, so
            # the copy must not claim it is definitely a billing problem.
            raise RealtyApiError(
                "RealtyAPI answered HTTP 402 (payment required): the key may be invalid "
                "or out of credits. Check it at https://www.realtyapi.io/dashboard — "
                "manual property values still work.",
                status_code=402,
            )
        if response.status_code == 429:
            raise RealtyApiError("RealtyAPI rate-limited the request. Try again shortly.", status_code=429)
        if response.status_code >= 400:
            message = ""
            try:
                body = response.json()
                if isinstance(body, dict):
                    message = str(body.get("message") or body.get("error") or "")
            except ValueError:
                pass
            detail = f" ({message[:160]})" if message else ""
            raise RealtyApiError(
                f"RealtyAPI returned HTTP {response.status_code}{detail}.", status_code=response.status_code
            )
        try:
            payload = response.json()
        except ValueError as err:
            raise RealtyApiError("RealtyAPI returned a non-JSON response.") from err
        if not isinstance(payload, dict):
            raise RealtyApiError("RealtyAPI returned an unexpected response shape.")
        return payload

    # -- valuation ---------------------------------------------------------
    def market_value(self, *, address: str, apn: str | None = None) -> MarketValue:
        problem = self._config.validation_problem()
        if problem:
            raise RealtyApiAuthError(problem)

        errors: list[RealtyApiError] = []
        try:
            payload = self._get(self._zillow, "/pro/byaddress", {"propertyaddress": address})
            if payload:
                value, raw_date, raw_address = _walk(payload)
                if value is not None:
                    return MarketValue(
                        value=value,
                        source="zillow",
                        as_of=_parse_date(raw_date) or date.today(),
                        matched_address=_address_text(raw_address) or address,
                        external_id=_identifier(payload, {"zpid"}),
                        details={"provider": "zillow"},
                    )
                errors.append(
                    RealtyApiError("Zillow returned a record without a Zestimate.")
                )
        except RealtyApiError as err:
            errors.append(err)

        try:
            payload = self._get(self._redfin, "/detailsbyaddress", {"property_address": address})
            if payload:
                value, raw_date, raw_address = _walk(payload)
                if value is not None:
                    return MarketValue(
                        value=value,
                        source="redfin",
                        as_of=_parse_date(raw_date) or date.today(),
                        matched_address=_address_text(raw_address) or address,
                        details={"provider": "redfin"},
                    )
                property_id = _identifier(payload, {"propertyid"})
                listing_id = _identifier(payload, {"listingid"})
                if property_id and listing_id:
                    avm = self._get(
                        self._redfin,
                        "/avm",
                        {"property_id": property_id, "listing_id": listing_id},
                    )
                    if avm:
                        value, raw_date, raw_address = _walk(avm)
                        if value is not None:
                            return MarketValue(
                                value=value,
                                source="redfin",
                                as_of=_parse_date(raw_date) or date.today(),
                                matched_address=_address_text(raw_address) or address,
                                external_id=property_id,
                                details={"provider": "redfin", "listing_id": listing_id},
                            )
                errors.append(
                    RealtyApiError("Redfin returned a record without an estimate.")
                )
        except RealtyApiError as err:
            errors.append(err)

        suffix = f" (APN {apn})" if apn else ""
        if errors:
            # A rejected key outranks an exhausted/limited one: telling the user to
            # top up credits when the key is simply wrong wastes their time.
            auth_errors = [err for err in errors if isinstance(err, RealtyApiAuthError)]
            primary = auth_errors[0] if auth_errors else errors[0]
            message = f"No market value for {address}{suffix}. {primary}"
            if isinstance(primary, RealtyApiAuthError):
                raise RealtyApiAuthError(message, status_code=primary.status_code)
            raise RealtyApiError(message, status_code=primary.status_code)
        raise RealtyApiError(
            f"Neither Zillow nor Redfin returned an estimate for {address}{suffix}. "
            "Enter the value manually."
        )

    # -- diagnostics -------------------------------------------------------
    def access_report(self) -> list[ProviderAccess]:
        """Probe each provider with a cheap autocomplete request."""
        problem = self._config.validation_problem()
        if problem:
            return [ProviderAccess(provider="Key", path="", ok=False, message=problem)]
        report: list[ProviderAccess] = []
        for provider, base in (("Zillow", self._zillow), ("Redfin", self._redfin)):
            path = "/autocomplete"
            try:
                response = self._request(base, path, {"query": "1 Main St"})
            except RealtyApiError as err:
                report.append(ProviderAccess(provider=provider, path=path, ok=False, message=str(err)))
                continue
            message: str | None = None
            if not response.is_success:
                try:
                    body = response.json()
                    message = str(body.get("message") or body.get("error") or "") or None
                except ValueError:
                    message = response.text[:160] or None
                if response.status_code == 401:
                    message = "Key rejected"
                elif response.status_code == 402:
                    message = "No credits left on this key"
            report.append(
                ProviderAccess(
                    provider=provider,
                    path=path,
                    ok=response.is_success,
                    status_code=response.status_code,
                    message=message,
                )
            )
        return report
