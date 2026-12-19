"""Subscription tracking: monthly/yearly cost, price changes, keep/cancel."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import User
from app.models.transactions import RecurringTransactionRule
from app.schemas.triage import SubscriptionOut, SubscriptionOverview, SubscriptionUpdate
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member
from app.services.subscriptions import list_subscriptions, subscription_row

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


@router.get("", response_model=SubscriptionOverview)
def get_subscriptions(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> SubscriptionOverview:
    return list_subscriptions(db, user.household_id)


@router.patch("/{rule_id}", response_model=SubscriptionOut)
def update_subscription(
    rule_id: uuid.UUID,
    payload: SubscriptionUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> SubscriptionOut:
    enforce_csrf(request)
    rule = db.get(RecurringTransactionRule, rule_id)
    if rule is None or rule.household_id != user.household_id:
        raise HTTPException(404, "Subscription not found")
    if payload.triage_status is not None:
        rule.triage_status = payload.triage_status
    if payload.notes is not None:
        rule.notes = payload.notes
    db.commit()
    return subscription_row(db, user.household_id, rule)
