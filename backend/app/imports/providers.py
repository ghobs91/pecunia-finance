"""Provider abstraction layer.

Connectors implement `ProviderProtocol` (or a richer protocol) and
register in PROVIDER_REGISTRY. Providers convert source data into
provider-neutral `RawTransaction` / `RawBalance` dataclasses, which the
canonical import service (`services.imports`) normalizes, dedupes, and
persists. Providers never write to the database directly.

Implemented: CSV (csv_import.py, UI-driven), SimpleFIN (read-only bridge),
and a mock provider for tests. Plaid / OFX-QFX follow the same pattern.
No real credentials are ever used in tests.
"""

from __future__ import annotations

from datetime import date

from app.imports.csv_import import RawBalance, RawTransaction
from app.imports.simplefin_provider import SimpleFinProvider
from app.logging_conf import get_logger

log = get_logger("pecunia.imports.providers")


class MockProvider:
    """Deterministic fixture provider used in tests and demos."""

    name = "mock_provider"

    def __init__(self):
        self._generated: dict[str, list[RawTransaction]] = {}

    def fetch_transactions(self, institution, since: date) -> list[RawTransaction]:
        from decimal import Decimal

        txns = []
        for offset in range(5):
            txns.append(
                RawTransaction(
                    external_id=f"mock-{institution.id}-{since.isoformat()}-{offset}",
                    posted_date=since,
                    amount=Decimal("-10.50"),
                    payee="Mock Grocery",
                    description=f"Mock transaction {offset}",
                    currency="USD",
                )
            )
        return txns

    def fetch_balances(self, institution) -> list[RawBalance]:
        from decimal import Decimal

        return [RawBalance(as_of_date=date.today(), balance=Decimal("1000.00"))]


PROVIDER_REGISTRY: dict[str, object] = {
    "mock_provider": MockProvider(),
    "simplefin": SimpleFinProvider(),
}


def get_provider(name: str):
    """Return a provider instance by connector name, or None if unsupported."""
    return PROVIDER_REGISTRY.get(name)
