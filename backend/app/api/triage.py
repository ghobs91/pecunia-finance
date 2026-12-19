"""Triage inbox: one place for decisions that need the household."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import User
from app.schemas.triage import (
    TriageDismissRequest,
    TriageDismissResponse,
    TriageInboxOut,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.triage import build_triage_inbox, dismiss_item

router = APIRouter(prefix="/triage", tags=["triage"])


@router.get("/inbox", response_model=TriageInboxOut)
def get_triage_inbox(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> TriageInboxOut:
    return build_triage_inbox(db, user.household_id)


@router.post("/dismiss", response_model=TriageDismissResponse)
def dismiss_triage_item(
    payload: TriageDismissRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> TriageDismissResponse:
    enforce_csrf(request)
    result = dismiss_item(
        db, user.household_id, item_key=payload.item_key, kind=payload.kind
    )
    return TriageDismissResponse(**result)
