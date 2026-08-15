"""SimpleFIN connector.

SimpleFIN (https://www.simplefin.org) is a read-only personal-finance
bridge. The user creates a "setup token" at the bridge and enters it
here. The provider authenticates with HTTP Basic (username = setup
token) against the SimpleFIN bridge endpoint and maps the response into
the canonical RawTransaction / RawBalance shapes.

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

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.config import settings
from app.imports.csv_import import RawBalance, RawTransaction
from app.logging_conf import get_logger
from app.security.encryption import decrypt_json

log = get_logger("pecunia.imports.simplefin")


@dataclass
class SimpleFinSourceAccount:
    """One account reported by the SimpleFIN bridge."""

    source_id: str
    name: str
    currency: str
    balance: Decimal | None
    available_balance: Decimal | None
    balance_date: date | None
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


def _date_from_unix(value: Any) -> date | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=UTC).date()
    except (ValueError, OSError, OverflowError):
        return None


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
        setup_token = config.get("setup_token")
        if not setup_token:
            raise SimpleFinError("Stored SimpleFIN config has no setup_token")
        return config

    # -- fetch ---------------------------------------------------------------

    def fetch(self, institution) -> SimpleFinFetchResult:
        config = self.get_credentials(institution)
        base_url = (config.get("base_url") or self.base_url).rstrip("/")
        auth = httpx.BasicAuth(config["setup_token"], "")
        try:
            with httpx.Client(
                base_url=base_url,
                auth=auth,
                transport=self.transport,
                timeout=30,
                headers={"Accept": "application/json"},
            ) as client:
                resp = client.get("/simplefin")
                resp.raise_for_status()
                payload = resp.json()
        except httpx.HTTPError as exc:
            raise SimpleFinError(f"SimpleFIN request failed: {exc}") from exc

        result = SimpleFinFetchResult(errors=[str(e) for e in payload.get("errors", [])])
        for acct in payload.get("accounts", []):
            result.source_accounts.append(self._parse_account(acct))
        return result

    def _parse_account(self, acct: dict) -> SimpleFinSourceAccount:
        source = SimpleFinSourceAccount(
            source_id=str(acct.get("id") or ""),
            name=str(acct.get("name") or "Unknown account"),
            currency=str(acct.get("currency") or "USD"),
            balance=_dec(acct.get("balance")),
            available_balance=_dec(acct.get("available-balance")),
            balance_date=_date_from_unix(acct.get("balance-date")),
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
        result = self.fetch(institution)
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
