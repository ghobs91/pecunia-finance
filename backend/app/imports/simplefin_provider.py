"""SimpleFIN connector.

SimpleFIN (https://www.simplefin.org) is a read-only personal-finance
bridge. The user creates a "setup token" at the bridge and enters it
here; the token is a *base64 blob that decodes to a claim URL*, good for
one use. Claiming it (POST to the decoded URL with the base64 token as
the Basic-auth username and an empty password) returns an **access URL**
that carries its own credentials, and that access URL is what every
later read uses. Both steps live in this module so the
API layer only has to store one secret.

Legacy configs that stored a bare setup token still work: `fetch` falls
back to sending the token as Basic auth against `simplefin_base_url`.

Security notes:
- The setup token is stored encrypted at rest (institution.connector_config_encrypted,
  Fernet with ENCRYPTION_KEY). It never appears in responses or logs.
- Only GET requests are made. SimpleFIN is read-only; nothing is ever
  written back to the financial institution.
- Amounts arrive signed (negative = money out). Dates are Unix epochs
  converted with UTC; the balance sign is normalized in the sync service
  to Pecunia's canonical convention (liabilities negative).
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.config import settings
from app.imports.csv_import import RawBalance, RawTransaction
from app.logging_conf import get_logger
from app.security.encryption import decrypt_json

log = get_logger("pecunia.imports.simplefin")

# The bridge answers with *today's* transactions only when no date window is
# sent, so every read must carry an explicit start-date/end-date. One request
# may span at most 90 days and the bridge recommends 45, so longer lookbacks
# are split into consecutive windows and merged.
MAX_WINDOW_DAYS = 45



@dataclass
class SimpleFinSourceAccount:
    """One account reported by the SimpleFIN bridge."""

    source_id: str
    name: str
    currency: str
    balance: Decimal | None
    available_balance: Decimal | None
    balance_date: date | None
    # Institution reported for this account via SimpleFIN's optional `org`
    # object. One access URL can cover accounts at several banks, so each
    # account carries its own bank instead of inheriting the connection name.
    org_name: str | None = None
    org_domain: str | None = None
    org_url: str | None = None
    raw_transactions: list[RawTransaction] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class SimpleFinFetchResult:
    source_accounts: list[SimpleFinSourceAccount] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class SimpleFinError(RuntimeError):
    pass


def _dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _epoch_start(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())


def _epoch_end(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=UTC).timestamp())


def date_windows(start: date, end: date, *, max_days: int = MAX_WINDOW_DAYS) -> Iterator[tuple[date, date]]:
    """Yield inclusive (start, end) windows of at most ``max_days`` days."""
    cursor = start
    while cursor <= end:
        window_end = min(cursor + timedelta(days=max_days - 1), end)
        yield cursor, window_end
        cursor = window_end + timedelta(days=1)


def _date_from_unix(value: Any) -> date | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=UTC).date()
    except (ValueError, OSError, OverflowError):
        return None


def _org_display_name(org: dict[str, Any]) -> str | None:
    """Human-readable bank name from a SimpleFIN `org` object.

    The protocol only guarantees `domain`; `name` and `url` are optional. When
    the name is missing, fall back to the domain's first label so accounts are
    still grouped under a plausible bank instead of the connector's name.
    """
    name = str(org.get("name") or "").strip()
    if name:
        return name[:160]
    domain = str(org.get("domain") or "").strip().lower()
    if not domain:
        return None
    host = domain.split("://")[-1].split("/")[0]
    if host.startswith("www."):
        host = host[4:]
    label = host.split(".")[0].replace("-", " ").replace("_", " ").strip()
    return label.title()[:160] or None


def _org_fields(acct: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    org = acct.get("org")
    if not isinstance(org, dict):
        return None, None, None
    name = _org_display_name(org)
    domain = str(org.get("domain") or "").strip() or None
    url = str(org.get("url") or "").strip() or None
    if url is None and domain:
        url = f"https://{domain.split('://')[-1].split('/')[0]}"
    return name, domain, url


def _looks_like_access_url(value: str) -> bool:
    """An access URL carries credentials in the authority: https://user:pass@host/simplefin."""
    if "://" not in value:
        return False
    authority = value.split("://", 1)[1].split("/", 1)[0]
    return "@" in authority


def split_access_url(access_url: str) -> tuple[str, str, str, str]:
    """Return (base_url, username, password, path) from a SimpleFIN access URL."""
    try:
        url = httpx.URL(access_url)
    except Exception as exc:  # httpx raises InvalidURL
        raise SimpleFinError(f"SimpleFIN access URL is not a valid URL: {exc}") from exc
    if not url.host:
        raise SimpleFinError("SimpleFIN access URL has no host")
    if not url.username:
        raise SimpleFinError(
            "SimpleFIN access URL must carry credentials (user:password@host). "
            "Paste the full access URL returned by the bridge."
        )
    base = f"{url.scheme}://{url.host}"
    if url.port:
        base = f"{base}:{url.port}"
    path = url.path or "/simplefin"
    return base, url.username, (url.password or ""), path


def _error_messages(payload: dict) -> list[str]:
    """Collect error strings from either protocol shape.

    The bridge returns ``{"errors": ["..."]}`` on the plain endpoint and
    ``{"errlist": [{"code": "...", "msg": "..."}]}`` when version=2 is requested.
    """
    messages = [str(e) for e in payload.get("errors") or [] if str(e).strip()]
    for entry in payload.get("errlist") or []:
        if isinstance(entry, dict):
            msg = entry.get("msg") or entry.get("message")
            if msg:
                messages.append(str(msg))
        elif entry:
            messages.append(str(entry))
    return messages


def _friendly_error(messages: list[str], status: int) -> str:
    joined = "; ".join(dict.fromkeys(messages))
    if "no connections available" in joined.lower():
        return (
            "SimpleFIN has no bank connections for this access URL yet. Connect your "
            "bank at the SimpleFIN bridge (beta-bridge.simplefin.org → Connect an "
            "account), then sync again."
        )
    if status in (401, 403):
        # The bridge answers 403 "Forbidden" once an access URL has been invalidated,
        # which is what happens when the setup token backing it is claimed again.
        return (
            f"SimpleFIN refused this access URL (HTTP {status}). Access URLs stop "
            "working when their setup token is claimed again, so create a fresh setup "
            "token at beta-bridge.simplefin.org and paste it in Settings → Connectors."
        )
    return f"SimpleFIN reported (HTTP {status}): {joined}"


def _error_detail(response: httpx.Response) -> str:
    """Short, human-readable detail from a failed claim — never a page of HTML."""
    body = " ".join((response.text or "").split())
    if not body or body.startswith("<"):
        return "."
    return f": {body[:200]}"


def decode_setup_token(setup_token: str) -> str | None:
    """Return the claim URL encoded in a setup token, or None if it is not base64.

    The bridge hands out a base64 blob that decodes to
    ``https://<bridge>/simplefin/claim/<id>`` — that URL is the target of the
    claim POST, but it is NOT its own credential.
    """
    compact = "".join(setup_token.split())
    if not compact or compact.lower().startswith("http"):
        return None
    try:
        decoded = base64.b64decode(compact + "=" * (-len(compact) % 4), validate=True).decode()
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    return decoded if decoded.lower().startswith("http") else None


def claim_setup_token(
    setup_token: str,
    *,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 30.0,
) -> str:
    """Claim a setup token and return the access URL it yields.

    Verified against the real bridge: the setup token is *base64*, it decodes to
    the claim URL, and the claim is a POST to that decoded URL whose basic-auth
    username is the original base64 token (empty password). The response body is
    the access URL, which carries its own credentials and is what gets stored.

    Setup tokens are single-use; claiming one twice answers 403
    "Forbidden (was it already claimed?)".
    """
    token = setup_token.strip()
    if not token:
        raise SimpleFinError("Setup token is empty")

    claim_url = decode_setup_token(token)
    if claim_url is None:
        # Tolerate a pasted claim URL (older bridges / manual setups).
        if token.lower().startswith("http"):
            claim_url = token
        else:
            raise SimpleFinError(
                "That does not look like a SimpleFIN setup token. Paste the base64 "
                "token from the bridge, or an access URL that contains user:pass@."
            )

    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            response = client.post(
                claim_url,
                auth=httpx.BasicAuth(token, ""),
                headers={"Accept": "text/plain"},
            )
    except httpx.HTTPError as exc:
        raise SimpleFinError(f"Could not reach the SimpleFIN bridge: {exc}") from exc

    if response.status_code == 200:
        body = response.text.strip()
        if not _looks_like_access_url(body):
            raise SimpleFinError(
                "SimpleFIN answered without an access URL (user:pass@host). "
                "The setup token may already have been claimed — create a fresh one."
            )
        log.info("simplefin_token_claimed", host=split_access_url(body)[0])
        return body

    if response.status_code in (401, 403):
        raise SimpleFinError(
            f"SimpleFIN refused the setup token (HTTP {response.status_code})"
            f"{_error_detail(response)} Setup tokens are single-use; if this one was "
            "already claimed, create a new one at the bridge."
        )

    raise SimpleFinError(
        f"SimpleFIN claim failed (HTTP {response.status_code}){_error_detail(response)}"
    )


class SimpleFinProvider:
    """ProviderProtocol implementation for SimpleFIN."""

    name = "simplefin"

    def __init__(self, base_url: str | None = None, transport: httpx.BaseTransport | None = None):
        self.base_url = (base_url or settings.simplefin_base_url).rstrip("/")
        self.transport = transport

    # -- credentials -------------------------------------------------------

    def get_credentials(self, institution) -> dict:
        if not institution.connector_config_encrypted:
            raise SimpleFinError("No SimpleFIN credentials configured for this institution")
        try:
            config = decrypt_json(institution.connector_config_encrypted)
        except ValueError as exc:
            raise SimpleFinError(str(exc)) from exc
        if not config.get("access_url") and not config.get("setup_token"):
            raise SimpleFinError("Stored SimpleFIN config has neither an access URL nor a setup token")
        return config

    def _http(self, config: dict) -> tuple[str, httpx.BasicAuth, str]:
        """Resolve (base_url, auth, path) for this config."""
        access_url = config.get("access_url")
        if access_url:
            base, username, password, path = split_access_url(access_url)
            return base, httpx.BasicAuth(username, password), path
        base = (config.get("base_url") or self.base_url).rstrip("/")
        return base, httpx.BasicAuth(config["setup_token"], ""), "/simplefin"

    # -- fetch ---------------------------------------------------------------

    def fetch(
        self,
        institution,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> SimpleFinFetchResult:
        return self.fetch_windowed(institution, start_date=start_date, end_date=end_date)

    def fetch_windowed(
        self,
        institution,
        *,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> SimpleFinFetchResult:
        """Fetch an explicit date window and merge every account's transactions.

        Without a window the bridge returns only today's transactions — the
        bug behind "several accounts connected, two transactions imported".
        Defaults to ``settings.simplefin_lookback_days`` of history; a window
        longer than 45 days is split into consecutive requests because the
        bridge caps one request at 90 days. Accounts and transactions are
        merged by id, so overlaps are harmless.
        """
        end = end_date or datetime.now(UTC).date()
        start = start_date or (end - timedelta(days=settings.simplefin_lookback_days))
        if start > end:
            start = end

        config = self.get_credentials(institution)
        base_url, auth, path = self._http(config)
        url = f"{path.rstrip('/')}/accounts"
        windows = list(date_windows(start, end))
        accounts: dict[str, SimpleFinSourceAccount] = {}
        errors: list[str] = []

        try:
            with httpx.Client(
                base_url=base_url,
                auth=auth,
                transport=self.transport,
                timeout=30,
                headers={"Accept": "application/json"},
            ) as client:
                # The access URL points at the bridge's base path; the data
                # endpoint hangs off it (/simplefin/accounts).
                for window_start, window_end in windows:
                    resp = client.get(
                        url,
                        params={
                            "start-date": _epoch_start(window_start),
                            "end-date": _epoch_end(window_end),
                        },
                    )
                    try:
                        payload = resp.json()
                    except ValueError:
                        raise SimpleFinError(
                            "SimpleFIN returned a non-JSON response "
                            f"(HTTP {resp.status_code}). Check that the stored access "
                            "URL is complete."
                        ) from None

                    messages = _error_messages(payload)
                    if messages and not payload.get("accounts"):
                        # The bridge answers 400 with this shape when nothing is connected yet.
                        raise SimpleFinError(_friendly_error(messages, resp.status_code))
                    for message in messages:
                        if message not in errors:
                            errors.append(message)

                    for acct in payload.get("accounts", []):
                        self._merge_account(accounts, acct)
        except httpx.HTTPError as exc:
            raise SimpleFinError(f"Could not reach the SimpleFIN bridge: {exc}") from exc

        result = SimpleFinFetchResult(source_accounts=list(accounts.values()), errors=errors)
        log.info(
            "simplefin_fetch",
            window_start=start.isoformat(),
            window_end=end.isoformat(),
            requests=len(windows),
            accounts=len(result.source_accounts),
            transactions=sum(len(a.raw_transactions) for a in result.source_accounts),
        )
        return result

    def _merge_account(
        self, accounts: dict[str, SimpleFinSourceAccount], acct: dict
    ) -> None:
        """Add one window's account, merging transactions into a previous window."""
        parsed = self._parse_account(acct)
        existing = accounts.get(parsed.source_id)
        if existing is None:
            accounts[parsed.source_id] = parsed
            return

        # The balance is current in every response; keep the newest one.
        if parsed.balance_date and (
            existing.balance_date is None or parsed.balance_date >= existing.balance_date
        ):
            existing.balance = parsed.balance
            existing.available_balance = parsed.available_balance
            existing.balance_date = parsed.balance_date
        existing.raw = parsed.raw

        seen = {t.external_id for t in existing.raw_transactions if t.external_id}
        for txn in parsed.raw_transactions:
            if txn.external_id:
                if txn.external_id in seen:
                    continue
                seen.add(txn.external_id)
            existing.raw_transactions.append(txn)

    def _parse_account(self, acct: dict) -> SimpleFinSourceAccount:
        org_name, org_domain, org_url = _org_fields(acct)
        source = SimpleFinSourceAccount(
            source_id=str(acct.get("id") or ""),
            name=str(acct.get("name") or "Unknown account"),
            currency=str(acct.get("currency") or "USD"),
            balance=_dec(acct.get("balance")),
            available_balance=_dec(acct.get("available-balance")),
            balance_date=_date_from_unix(acct.get("balance-date")),
            org_name=org_name,
            org_domain=org_domain,
            org_url=org_url,
            raw=acct,
        )
        for txn in acct.get("transactions", []):
            source.raw_transactions.append(
                RawTransaction(
                    external_id=str(txn.get("id")) if txn.get("id") is not None else None,
                    posted_date=_date_from_unix(txn.get("posted") or txn.get("transacted_at")),
                    authorized_date=_date_from_unix(txn.get("transacted_at")),
                    amount=_dec(txn.get("amount")),
                    currency=source.currency,
                    payee=txn.get("payee"),
                    description=txn.get("description") or txn.get("memo"),
                    is_pending=bool(txn.get("pending", False)),
                    source_account_id=source.source_id,
                    raw=txn,
                )
            )
        return source

    # -- ProviderProtocol -----------------------------------------------------

    def fetch_transactions(self, institution, since: date) -> list[RawTransaction]:
        result = self.fetch(institution, start_date=since)
        return [
            t
            for acct in result.source_accounts
            for t in acct.raw_transactions
            if t.posted_date is None or t.posted_date >= since
        ]

    def fetch_balances(self, institution) -> list[RawBalance]:
        result = self.fetch(institution)
        return [
            RawBalance(
                external_id=f"{acct.source_id}:{acct.balance_date.isoformat()}" if acct.balance_date else acct.source_id,
                as_of_date=acct.balance_date,
                balance=acct.balance,
                currency=acct.currency,
                raw=acct.raw,
            )
            for acct in result.source_accounts
        ]
