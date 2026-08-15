"""Provider abstraction layer.

Real connectors (Plaid, SimpleFIN, OFX/QFX, broker CSV) are future work.
They will implement `ProviderProtocol` and register in PROVIDER_REGISTRY.
This MVP ships only the CSV provider (fully implemented in csv_import.py)
and a mock provider for tests. No real credentials are ever used here.
"""

from __future__ import annotations

from datetime import date

from app.imports.csv_import import RawBalance, RawTransaction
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
}


def get_provider(name: str):
    """Return a provider instance by connector name, or None if unsupported."""
    return PROVIDER_REGISTRY.get(name)
