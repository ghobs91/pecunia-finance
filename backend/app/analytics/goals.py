"""Goal progress: measured from the account that actually holds the money."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.base import AnalyticResult, money, safe_div, today_utc
from app.models.accounts import FinancialAccount
from app.models.planning import FinancialGoal
from app.models.transactions import Transaction

SAVINGS_WINDOW_MONTHS = 6
DAYS_PER_MONTH = 30.44


def _months_between(start: date, end: date) -> float:
    return (end - start).days / DAYS_PER_MONTH


def _account_balance(db: Session, account: FinancialAccount, as_of: date) -> float:
    """Recorded balance at ``as_of``: newest snapshot on/before it, else current_balance."""
    from app.models.accounts import AccountBalanceSnapshot

    snapshot = db.scalars(
        select(AccountBalanceSnapshot)
        .where(
            AccountBalanceSnapshot.account_id == account.id,
            AccountBalanceSnapshot.as_of_date <= as_of,
        )
        .order_by(AccountBalanceSnapshot.as_of_date.desc())
        .limit(1)
    ).first()
    if snapshot is not None:
        return float(snapshot.balance)
    return float(account.current_balance or 0)


def _average_monthly_saving(db: Session, account_id, as_of: date) -> float | None:
    """Net money that flowed into the account per month over the recent window."""
    start = as_of - timedelta(days=int(SAVINGS_WINDOW_MONTHS * DAYS_PER_MONTH))
    net = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.account_id == account_id,
            Transaction.posted_date > start,
            Transaction.posted_date <= as_of,
            Transaction.status == "posted",
        )
    )
    if net is None:
        return None
    return float(net) / SAVINGS_WINDOW_MONTHS


def calculate_goal_progress(
    db: Session, household_id, *, as_of: date | None = None
) -> dict:
    today = as_of or today_utc()
    goals = db.scalars(
        select(FinancialGoal)
        .where(FinancialGoal.household_id == household_id)
        .order_by(FinancialGoal.target_date.asc().nulls_last(), FinancialGoal.name)
    ).all()
    accounts = {
        a.id: a
        for a in db.scalars(
            select(FinancialAccount).where(FinancialAccount.household_id == household_id)
        ).all()
    }

    rows = []
    for goal in goals:
        target = float(goal.target_amount) if goal.target_amount is not None else None
        account = accounts.get(goal.account_id) if goal.account_id else None
        current = _account_balance(db, account, today) if account is not None else None
        progress = safe_div(current, target) if current is not None and target else None

        months_left = None
        required_monthly = None
        if goal.target_date is not None:
            months_left = max(_months_between(today, goal.target_date), 0.0)
            if current is not None and target is not None and months_left > 0:
                required_monthly = max(target - current, 0.0) / months_left

        average = (
            _average_monthly_saving(db, account.id, today) if account is not None else None
        )
        projected_date = None
        if (
            current is not None
            and target is not None
            and average is not None
            and average > 0
            and current < target
        ):
            months_needed = (target - current) / average
            projected_date = today + timedelta(days=int(months_needed * DAYS_PER_MONTH))

        if goal.status != "active":
            state = goal.status
        elif target is None:
            state = "no_target"
        elif current is None:
            state = "not_linked"
        elif current >= target:
            state = "reached"
        elif goal.target_date is not None and goal.target_date < today:
            state = "overdue"
        elif goal.target_date is None:
            state = "no_deadline"
        elif required_monthly is None or required_monthly <= 0:
            state = "on_track"
        elif average is not None and average >= required_monthly:
            state = "on_track"
        else:
            state = "behind"

        rows.append(
            {
                "goal_id": str(goal.id),
                "name": goal.name,
                "goal_type": goal.goal_type,
                "status": goal.status,
                "state": state,
                "target_amount": money(target),
                "target_date": goal.target_date.isoformat() if goal.target_date else None,
                "account_id": str(goal.account_id) if goal.account_id else None,
                "account_name": account.name if account is not None else None,
                "current_amount": money(current),
                "remaining_amount": money(target - current) if target is not None and current is not None else None,
                "progress": money(progress, 4),
                "months_left": money(months_left, 1) if months_left is not None else None,
                "required_monthly": money(required_monthly),
                "average_monthly_saving": money(average),
                "projected_completion": projected_date.isoformat() if projected_date else None,
            }
        )

    caveats = [
        "Progress is the recorded balance of the linked account: the newest balance "
        "snapshot on or before today, or the account's current balance when there is no "
        "snapshot. It is never inferred from goal transactions.",
        f"'Average monthly saving' is the net flow into that account over the last "
        f"{SAVINGS_WINDOW_MONTHS} months divided by {SAVINGS_WINDOW_MONTHS}, so money moved "
        "out counts against it.",
    ]
    if any(r["state"] == "not_linked" for r in rows):
        caveats.append(
            "Goals without a linked account show no progress: Pecunia does not guess which "
            "account is meant to fund a goal."
        )

    return AnalyticResult(
        name="calculate_goal_progress",
        inputs={"as_of": today.isoformat()},
        date_range={"start": None, "end": today.isoformat()},
        included_accounts=sorted({r["account_name"] for r in rows if r["account_name"]}),
        excluded_accounts=[],
        metrics={
            "goals": rows,
            "goal_count": len(rows),
            "active_count": sum(1 for r in rows if r["status"] == "active"),
            "reached_count": sum(1 for r in rows if r["state"] == "reached"),
            "behind_count": sum(1 for r in rows if r["state"] == "behind"),
            "overdue_count": sum(1 for r in rows if r["state"] == "overdue"),
            "unlinked_count": sum(1 for r in rows if r["state"] == "not_linked"),
            "required_monthly_total": money(
                sum(r["required_monthly"] or 0 for r in rows if r["status"] == "active")
            ),
            "target_total": money(sum(r["target_amount"] or 0 for r in rows)),
            "current_total": money(sum(r["current_amount"] or 0 for r in rows)),
        },
        caveats=caveats,
        methodology=(
            "Each active goal is compared with the recorded balance of the account linked "
            "to it. Required monthly saving is the remaining amount divided by the months "
            "left until the target date; a goal is 'on track' when the account's recent net "
            "monthly inflow covers that requirement, 'behind' when it does not, 'overdue' when "
            "the target date has passed with money still missing, and 'reached' when the "
            "balance is at or above the target. A goal with no target date reports no "
            "deadline rather than inventing one."
        ),
    ).as_dict()
