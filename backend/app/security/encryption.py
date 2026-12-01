"""Field-level encryption for connector tokens stored at rest.

Uses Fernet (AES-128-CBC + HMAC) with an application key from
ENCRYPTION_KEY. When no key is configured (dev), tokens are rejected
rather than stored in plaintext.
"""

import json

from app.config import settings
from app.logging_conf import get_logger
from cryptography.fernet import Fernet, InvalidToken

log = get_logger("pecunia.security.encryption")

# Kept here so the API, the providers and the UI copy all point at the same fix.
UNREADABLE_HINT = (
    "The saved credential could not be decrypted because ENCRYPTION_KEY changed since it was "
    "saved. Nothing else is affected: paste the credential again in Settings → Connectors and it "
    "is re-encrypted under the current key."
)


class SecretUnreadable(ValueError):
    """Stored ciphertext was written with a different ENCRYPTION_KEY."""


def _fernet() -> Fernet | None:
    key = (settings.encryption_key or "").strip()
    if not key:
        return None
    try:
        return Fernet(key.encode())
    except Exception:
        log.error("encryption_key_invalid")
        return None


def encrypt_json(payload: dict) -> str:
    f = _fernet()
    if f is None:
        raise ValueError("ENCRYPTION_KEY is not configured; refusing to store secrets in plaintext")
    return f.encrypt(json.dumps(payload).encode()).decode()


def decrypt_json(blob: str | None) -> dict:
    if not blob:
        return {}
    f = _fernet()
    if f is None:
        raise ValueError("ENCRYPTION_KEY is not configured")
    try:
        return json.loads(f.decrypt(blob.encode()).decode())
    except (InvalidToken, json.JSONDecodeError, ValueError) as err:
        log.warning("stored_secret_unreadable")
        raise SecretUnreadable(UNREADABLE_HINT) from err


def audit_stored_secrets(db) -> dict:
    """Report connector credentials this key cannot open.

    A rotated ENCRYPTION_KEY is silent until someone hits Sync, which is how a
    credential ends up "mysteriously" unreadable. Startup calls this so the log
    says it plainly, with the institutions affected.
    """
    from app.models.accounts import Institution

    unreadable: list[str] = []
    readable = 0
    for inst in db.query(Institution).filter(Institution.connector_config_encrypted.isnot(None)):
        try:
            decrypt_json(inst.connector_config_encrypted)
            readable += 1
        except SecretUnreadable:
            unreadable.append(f"{inst.name} ({inst.id})")
    if unreadable:
        log.error("encryption_key_mismatch", unreadable=len(unreadable), readable=readable,
                  institutions=unreadable)
    return {"readable": readable, "unreadable": unreadable}
