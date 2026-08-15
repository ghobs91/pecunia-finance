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
        raise ValueError("Stored secret could not be decrypted (key mismatch or corruption)") from err
