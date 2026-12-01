"""Household membership management: list, promote/demote, deactivate, remove.

Roles: owner > member > viewer. Only owners may change roles or remove people.
Guards that matter:

* the household must always keep at least one **active owner** (otherwise the
  household becomes administratively unreachable);
* an owner cannot remove themselves (transfer ownership first);
* deactivating or removing a member revokes their live sessions immediately.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.logging_conf import get_logger
from app.models.accounts import FinancialAccount
from app.models.entities import Household, User
from app.models.enums import UserRole
from app.schemas.common import Message
from app.schemas.household import HouseholdOut, MemberOut, MemberUpdate
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_owner
from app.security.sessions import revoke_user_sessions

log = get_logger("pecunia.household")
router = APIRouter(prefix="/household", tags=["household"])


def _active_owner_count(db: Session, household_id) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.household_id == household_id,
                User.role == UserRole.owner,
                User.is_active.is_(True),
            )
        )
        or 0
    )


def _get_member(db: Session, household_id, member_id: uuid.UUID) -> User:
    member = db.get(User, member_id)
    if member is None or member.household_id != household_id:
        raise HTTPException(404, "Member not found")
    return member


@router.get("", response_model=HouseholdOut)
def get_household(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> HouseholdOut:
    household = db.get(Household, user.household_id)
    if household is None:
        raise HTTPException(404, "Household not found")
    members = db.scalar(
        select(func.count()).select_from(User).where(User.household_id == household.id)
    )
    accounts = db.scalar(
        select(func.count())
        .select_from(FinancialAccount)
        .where(FinancialAccount.household_id == household.id)
    )
    return HouseholdOut(
        id=household.id,
        name=household.name,
        currency=household.currency,
        timezone=household.timezone,
        member_count=int(members or 0),
        account_count=int(accounts or 0),
    )


@router.get("/members", response_model=list[MemberOut])
def list_members(
    db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> list[MemberOut]:
    rows = db.scalars(
        select(User).where(User.household_id == user.household_id).order_by(User.created_at)
    ).all()
    return [MemberOut.model_validate(m) for m in rows]


@router.patch("/members/{member_id}", response_model=MemberOut)
def update_member(
    member_id: uuid.UUID,
    payload: MemberUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> MemberOut:
    enforce_csrf(request)
    member = _get_member(db, user.household_id, member_id)
    changes = payload.model_dump(exclude_unset=True)

    new_role = changes.get("role", member.role.value)
    new_active = changes.get("is_active", member.is_active)
    loses_owner = member.role == UserRole.owner and (new_role != "owner" or not new_active)

    if loses_owner and _active_owner_count(db, user.household_id) <= 1:
        raise HTTPException(400, "A household must keep at least one active owner")

    if member.id == user.id and not new_active:
        raise HTTPException(400, "You cannot deactivate your own account")

    if "display_name" in changes:
        member.display_name = changes["display_name"]
    if "role" in changes:
        member.role = UserRole(changes["role"])
    if "is_active" in changes:
        member.is_active = bool(changes["is_active"])

    db.commit()

    if not member.is_active:
        revoked = revoke_user_sessions(db, member.id)
        log.info(
            "member_deactivated",
            member=str(member.id),
            by=str(user.id),
            sessions_revoked=revoked,
        )

    log.info("member_updated", member=str(member.id), by=str(user.id), fields=sorted(changes))
    return MemberOut.model_validate(member)


@router.delete("/members/{member_id}", response_model=Message)
def remove_member(
    member_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
) -> Message:
    enforce_csrf(request)
    member = _get_member(db, user.household_id, member_id)

    if member.id == user.id:
        raise HTTPException(400, "You cannot remove yourself; transfer ownership first")
    if member.role == UserRole.owner and _active_owner_count(db, user.household_id) <= 1:
        raise HTTPException(400, "A household must keep at least one active owner")

    revoked = revoke_user_sessions(db, member.id)
    db.delete(member)
    db.commit()
    log.info("member_removed", member=str(member_id), by=str(user.id), sessions_revoked=revoked)
    return Message(detail="Member removed")
