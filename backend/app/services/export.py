"""Local backup/export of normalized data.

Exports are JSON; optionally encrypted with a user-supplied passphrase
(PBKDF2-HMAC-SHA256 → Fernet). No cloud services are involved.
"""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime

from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import Household
from app.models.imports import ImportBatch, ImportMapping, ImportRecord
from app.models.investments import (
    InvestmentHoldingSnapshot,
    InvestmentSecurity,
    InvestmentTransaction,
)
from app.models.planning import AssetAllocationTarget, CashReservePolicy, FinancialGoal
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
from sqlalchemy import select
from sqlalchemy.orm import Session


def _rows(db: Session, model):
    return [
        {c.name: _jsonable(getattr(r, c.name)) for c in model.__table__.columns}
        for r in db.scalars(select(model)).all()
    ]


def _jsonable(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def export_normalized_data(db: Session, household_id) -> dict:
    """All normalized (non-raw, non-LLM) household data as a JSON-serializable dict."""
    models = [
        Household,
        FinancialAccount,
        Institution,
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
    ]
    payload = {
        "export_format": "pecunia-backup",
        "version": 1,
        "exported_at": datetime.now(UTC).isoformat(),
        "household_id": str(household_id),
        "tables": {},
    }
    for model in models:
        rows = _rows(db, model)
        # Institution connector configs are encrypted blobs; keep them opaque.
        if model is Institution:
            for row in rows:
                if row.get("connector_config_encrypted"):
                    row["connector_config_encrypted"] = "<encrypted-blob>"
        payload["tables"][model.__tablename__] = rows
    return payload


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
