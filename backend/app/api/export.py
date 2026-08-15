"""Local backup/export of normalized data."""

import json

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import User
from app.security.deps import get_current_user
from app.services.export import encrypt_export, export_normalized_data

router = APIRouter(prefix="/export", tags=["export"])


@router.get("/backup.json")
def export_json(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    """Plain JSON export (LAN only — contains household data)."""
    data = export_normalized_data(db, user.household_id)
    content = json.dumps(data, default=str, indent=2)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="pecunia-backup.json"'},
    )


@router.post("/backup.encrypted")
def export_encrypted(
    payload: dict,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """Passphrase-encrypted backup. payload: {"passphrase": "..."}"""
    passphrase = payload.get("passphrase")
    if not passphrase or len(passphrase) < 8:
        return Response(status_code=400, content=json.dumps({"detail": "Passphrase must be at least 8 characters"}))
    data = export_normalized_data(db, user.household_id)
    blob = encrypt_export(data, passphrase)
    return Response(
        content=blob,
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="pecunia-backup.pecunia-enc"'},
    )
