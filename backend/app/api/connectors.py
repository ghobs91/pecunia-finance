"""Connector configuration, status, and manual sync.

Credentials (the SimpleFIN access URL, or a one-use setup token that is
claimed here and never stored) are encrypted at rest with ENCRYPTION_KEY
and never returned to any client. If no encryption key is configured,
credentials are refused rather than stored in plaintext.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.imports.providers import get_provider
from app.imports.simplefin_provider import (
    SimpleFinError,
    _looks_like_access_url,
    claim_setup_token,
    split_access_url,
)
from app.logging_conf import get_logger
from app.models.accounts import Institution
from app.models.entities import User
from app.models.imports import ImportBatch
from app.schemas.common import Message
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.security.encryption import decrypt_json, encrypt_json
from app.services.sync import sync_institution

log = get_logger("pecunia.connectors.api")
router = APIRouter(prefix="/institutions", tags=["connectors"])

SUPPORTED_CONNECTORS = {"simplefin": {"fields": ["setup_token", "access_url", "base_url"]}}


class ConnectorConfigRequest(BaseModel):
    """Either a one-use setup token (claimed now) or an access URL (already claimed)."""

    setup_token: str = Field(min_length=8, max_length=2000)
    base_url: str | None = Field(default=None, max_length=255)


def _institution(db: Session, household_id, institution_id: uuid.UUID) -> Institution:
    inst = db.get(Institution, institution_id)
    if inst is None or inst.household_id != household_id:
        raise HTTPException(404, "Institution not found")
    return inst


@router.put("/{institution_id}/connector-config")
def set_connector_config(
    institution_id: uuid.UUID,
    payload: ConnectorConfigRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    inst = _institution(db, user.household_id, institution_id)
    submitted = payload.setup_token.strip()

    # Fail before claiming: a claim burns a single-use setup token, so refuse
    # up front when we could not store the result.
    if not settings.encryption_key:
        raise HTTPException(
            400,
            "ENCRYPTION_KEY is not configured on the server; refusing to store credentials in plaintext",
        )

    # A pasted access URL is already claimed elsewhere (SimpleFIN access URLs are
    # reusable, setup tokens are not) — store it as-is. Anything else is a setup
    # token, which must be claimed exactly once, now, and then discarded.
    if _looks_like_access_url(submitted):
        access_url, claimed = submitted, False
        try:
            split_access_url(access_url)
        except SimpleFinError as err:
            raise HTTPException(400, str(err)) from err
    else:
        try:
            access_url = claim_setup_token(submitted)
        except SimpleFinError as err:
            raise HTTPException(400, str(err)) from err
        claimed = True

    try:
        encrypted = encrypt_json({"access_url": access_url, "base_url": payload.base_url})
    except ValueError as err:
        raise HTTPException(
            400,
            "ENCRYPTION_KEY is not configured on the server; refusing to store credentials in plaintext",
        ) from err
    inst.connector_type = "simplefin"
    inst.connector_config_encrypted = encrypted
    db.commit()
    log.info(
        "connector_config_saved",
        institution=str(inst.id),
        connector="simplefin",
        claimed=claimed,
        host=split_access_url(access_url)[0],
    )
    return {"configured": True, "connector": "simplefin", "claimed": claimed}


@router.get("/{institution_id}/connector-status")
def connector_status(
    institution_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    inst = _institution(db, user.household_id, institution_id)
    latest_batch = db.scalar(
        select(ImportBatch)
        .where(ImportBatch.institution_id == inst.id)
        .order_by(ImportBatch.created_at.desc())
        .limit(1)
    )
    supported = inst.connector_type in SUPPORTED_CONNECTORS
    credential = None
    if inst.connector_config_encrypted:
        try:
            config = decrypt_json(inst.connector_config_encrypted)
            credential = "access_url" if config.get("access_url") else "setup_token"
        except ValueError:
            credential = "unreadable"
    return {
        "institution_id": str(inst.id),
        "connector": inst.connector_type,
        "configured": bool(inst.connector_config_encrypted),
        "credential": credential,
        "supported": supported,
        "last_sync": {
            "id": str(latest_batch.id),
            "source_type": latest_batch.source_type,
            "rows_imported": latest_batch.rows_imported,
            "rows_duplicate": latest_batch.rows_duplicate,
            "rows_error": latest_batch.rows_error,
            "created_at": latest_batch.created_at.isoformat() if latest_batch.created_at else None,
        }
        if latest_batch
        else None,
    }


@router.post("/{institution_id}/sync")
def sync_now(
    institution_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> dict:
    enforce_csrf(request)
    inst = _institution(db, user.household_id, institution_id)
    if get_provider(inst.connector_type) is None:
        raise HTTPException(400, f"No provider registered for connector '{inst.connector_type}'")
    try:
        return sync_institution(db, household_id=user.household_id, user=user, institution=inst)
    except Exception as exc:
        # Provider errors are user-actionable (bad token, network, encryption key).
        log.warning("connector_sync_failed", institution=str(inst.id), error=str(exc))
        raise HTTPException(400, f"Sync failed: {exc}") from exc


@router.delete("/{institution_id}/connector-config")
def clear_connector_config(
    institution_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    inst = _institution(db, user.household_id, institution_id)
    inst.connector_config_encrypted = None
    inst.connector_type = "csv"
    db.commit()
    return Message(detail="connector credentials removed")
