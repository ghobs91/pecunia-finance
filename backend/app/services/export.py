"""Local backup/export of normalized data.

Exports are JSON; optionally encrypted with a user-supplied passphrase
(PBKDF2-HMAC-SHA256 → Fernet). No cloud services are involved.

Every exported table is scoped to one household. Tables that carry a
``household_id`` are filtered directly; child tables (splits, import records,
holdings, property valuations) are filtered by their parent's household so a
backup can never contain another household's rows.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum

from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import Household
from app.models.imports import ImportBatch, ImportMapping, ImportRecord
from app.models.investments import (
    InvestmentHoldingSnapshot,
    InvestmentSecurity,
    InvestmentTransaction,
)
from app.models.planning import (
    AssetAllocationTarget,
    Budget,
    CashReservePolicy,
    FinancialGoal,
    FundLabel,
    HouseholdProfile,
)
from app.models.properties import Property, PropertyValuation
from app.models.transactions import (
    CategorizationRule,
    Category,
    Merchant,
    RecurringTransactionRule,
    Transaction,
    TransactionSplit,
)
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

# Order matters: parents precede children so a restore pass can insert in this
# order (or topologically sort within it).
EXPORT_MODELS: tuple[type, ...] = (
    Household,
    Institution,
    FinancialAccount,
    AccountBalanceSnapshot,
    Category,
    Merchant,
    Transaction,
    TransactionSplit,
    RecurringTransactionRule,
    CategorizationRule,
    InvestmentSecurity,
    InvestmentHoldingSnapshot,
    InvestmentTransaction,
    ImportBatch,
    ImportRecord,
    ImportMapping,
    FinancialGoal,
    CashReservePolicy,
    AssetAllocationTarget,
    HouseholdProfile,
    Budget,
    FundLabel,
    Property,
    PropertyValuation,
)

# Credentials and envelope keys are never part of a backup. The household
# re-enters connector/AVM credentials after a restore instead of carrying an
# encrypted blob whose key may not exist on the target install.
SECRET_COLUMNS: dict[str, frozenset[str]] = {
    "household": frozenset({"realty_config_encrypted"}),
    "institution": frozenset({"connector_config_encrypted"}),
}


def _household_select(model, household_id) -> Select:
    """A SELECT restricted to one household, for every exportable model."""
    if model is Household:
        return select(Household).where(Household.id == household_id)
    if hasattr(model, "household_id"):
        return select(model).where(model.household_id == household_id)
    if model is AccountBalanceSnapshot:
        return select(model).where(
            AccountBalanceSnapshot.account_id.in_(
                select(FinancialAccount.id).where(
                    FinancialAccount.household_id == household_id
                )
            )
        )
    if model is TransactionSplit:
        return select(model).where(
            TransactionSplit.transaction_id.in_(
                select(Transaction.id).where(Transaction.household_id == household_id)
            )
        )
    if model is ImportRecord:
        return select(model).where(
            ImportRecord.batch_id.in_(
                select(ImportBatch.id).where(ImportBatch.household_id == household_id)
            )
        )
    if model is InvestmentHoldingSnapshot:
        return select(model).where(
            InvestmentHoldingSnapshot.account_id.in_(
                select(FinancialAccount.id).where(
                    FinancialAccount.household_id == household_id
                )
            )
        )
    if model is PropertyValuation:
        return select(model).where(
            PropertyValuation.property_id.in_(
                select(Property.id).where(Property.household_id == household_id)
            )
        )
    raise RuntimeError(
        f"export model {model.__tablename__!r} has no household scope; "
        "add a filter before adding it to EXPORT_MODELS"
    )


def _rows(db: Session, model, household_id) -> list[dict]:
    secret = SECRET_COLUMNS.get(model.__tablename__, frozenset())
    columns = [c for c in model.__table__.columns if c.name not in secret]
    return [
        {c.name: _jsonable(getattr(row, c.name)) for c in columns}
        for row in db.scalars(_household_select(model, household_id)).all()
    ]


def _jsonable(value):
    """JSON-safe value; money stays a string so a restore is exact."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    return value


def export_normalized_data(db: Session, household_id) -> dict:
    """All normalized (non-raw, non-LLM) data for one household."""
    tables: dict[str, list[dict]] = {}
    for model in EXPORT_MODELS:
        tables[model.__tablename__] = _rows(db, model, household_id)

    household_rows = tables["household"]
    household = (
        {
            key: household_rows[0].get(key)
            for key in ("id", "name", "timezone", "currency")
        }
        if household_rows
        else None
    )
    return {
        "export_format": "pecunia-backup",
        "version": 1,
        "exported_at": datetime.now(UTC).isoformat(),
        "household_id": str(household_id),
        "household": household,
        "tables": tables,
    }


def encrypt_export(data: dict, passphrase: str) -> bytes:
    """Encrypt the export with a user passphrase. Returns a .pecunia-backup blob."""
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=b"pecunia-backup-v1", iterations=600_000)
    key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))
    token = Fernet(key).encrypt(json.dumps(data).encode())
    return b"PECUNIA1." + token


def decrypt_export(blob: bytes, passphrase: str) -> dict:
    """Decrypt a .pecunia-backup blob. Raises on wrong passphrase."""
    if not blob.startswith(b"PECUNIA1."):
        raise ValueError("Not a Pecunia backup file")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=b"pecunia-backup-v1", iterations=600_000)
    key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode()))
    return json.loads(Fernet(key).decrypt(blob[len(b"PECUNIA1."):]).decode())
