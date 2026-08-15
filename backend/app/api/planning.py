"""Planning configuration: goals, cash-reserve policy, allocation targets."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.entities import User
from app.models.planning import AssetAllocationTarget, CashReservePolicy, FinancialGoal
from app.schemas.common import Message
from app.schemas.transactions import (
    AllocationTargetCreate,
    AllocationTargetOut,
    GoalCreate,
    GoalOut,
    PolicyOut,
    PolicyUpdate,
)
from app.security.csrf import enforce_csrf
from app.security.deps import get_current_user, require_member

router = APIRouter(tags=["planning"])


# ---- Goals ---------------------------------------------------------------------

@router.get("/goals", response_model=list[GoalOut])
def list_goals(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[GoalOut]:
    return list(db.scalars(
        select(FinancialGoal).where(FinancialGoal.household_id == user.household_id)
        .order_by(FinancialGoal.status, FinancialGoal.target_date)
    ).all())


@router.post("/goals", response_model=GoalOut, status_code=201)
def create_goal(
    payload: GoalCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> GoalOut:
    enforce_csrf(request)
    goal = FinancialGoal(household_id=user.household_id, **payload.model_dump())
    db.add(goal)
    db.commit()
    return GoalOut.model_validate(goal)


@router.patch("/goals/{goal_id}", response_model=GoalOut)
def update_goal(
    goal_id: uuid.UUID,
    payload: dict,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> GoalOut:
    enforce_csrf(request)
    goal = db.get(FinancialGoal, goal_id)
    if goal is None or goal.household_id != user.household_id:
        raise HTTPException(404, "Goal not found")
    allowed = {"name", "goal_type", "target_amount", "target_date", "notes", "status"}
    for key, value in payload.items():
        if key in allowed:
            setattr(goal, key, value)
    db.commit()
    return GoalOut.model_validate(goal)


@router.delete("/goals/{goal_id}", response_model=Message)
def delete_goal(
    goal_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    goal = db.get(FinancialGoal, goal_id)
    if goal is None or goal.household_id != user.household_id:
        raise HTTPException(404, "Goal not found")
    db.delete(goal)
    db.commit()
    return Message(detail="goal deleted")


# ---- Cash-reserve policy ----------------------------------------------------------

@router.get("/cash-reserve-policy", response_model=PolicyOut)
def get_policy(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> PolicyOut:
    policy = db.scalar(select(CashReservePolicy).where(CashReservePolicy.household_id == user.household_id))
    if policy is None:
        policy = CashReservePolicy(
            household_id=user.household_id,
            target_months=6.0,
            included_account_types=["checking", "savings", "money_market", "certificate_of_deposit"],
        )
        db.add(policy)
        db.commit()
    return PolicyOut.model_validate(policy)


@router.put("/cash-reserve-policy", response_model=PolicyOut)
def update_policy(
    payload: PolicyUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> PolicyOut:
    enforce_csrf(request)
    policy = db.scalar(select(CashReservePolicy).where(CashReservePolicy.household_id == user.household_id))
    if policy is None:
        policy = CashReservePolicy(household_id=user.household_id)
        db.add(policy)
    policy.target_months = payload.target_months
    policy.included_account_types = payload.included_account_types
    policy.brokerage_cash_fraction = payload.brokerage_cash_fraction
    policy.notes = payload.notes
    db.commit()
    return PolicyOut.model_validate(policy)


# ---- Allocation targets -------------------------------------------------------------

@router.get("/allocation-targets", response_model=list[AllocationTargetOut])
def list_targets(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> list[AllocationTargetOut]:
    return list(db.scalars(
        select(AssetAllocationTarget).where(AssetAllocationTarget.household_id == user.household_id)
    ).all())


@router.post("/allocation-targets", response_model=AllocationTargetOut, status_code=201)
def create_target(
    payload: AllocationTargetCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> AllocationTargetOut:
    enforce_csrf(request)
    target = AssetAllocationTarget(household_id=user.household_id, **payload.model_dump())
    db.add(target)
    db.commit()
    return AllocationTargetOut.model_validate(target)


@router.delete("/allocation-targets/{target_id}", response_model=Message)
def delete_target(
    target_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_member),
) -> Message:
    enforce_csrf(request)
    target = db.get(AssetAllocationTarget, target_id)
    if target is None or target.household_id != user.household_id:
        raise HTTPException(404, "Target not found")
    db.delete(target)
    db.commit()
    return Message(detail="target deleted")
