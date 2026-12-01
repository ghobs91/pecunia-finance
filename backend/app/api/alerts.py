"""Read-only alert digest."""

from datetime import date

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.analytics.alerts import generate_alerts
from app.database import get_db
from app.models.entities import User
from app.security.deps import get_current_user

router = APIRouter(tags=["alerts"])


@router.get("/alerts")
def list_alerts(
    as_of: date | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    """Threshold alerts over the same analytics the pages use, newest state first."""
    return generate_alerts(db, user.household_id, as_of=as_of)
