"""Alerts: a short, deterministic list of things that need a human look.

Every alert is derived from numbers Pecunia already computes — budgets, cash projection,
recurring rules, unusual-transaction z-scores, duplicate pairs and goal progress. No model
decides what is important; each rule has a threshold in this file and carries its evidence.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import AnalyticResult, money, safe_div, today_utc
from app.analytics.budgets import calculate_budget_status
from app.analytics.goals import calculate_goal_progress
from app.analytics.reserves import project_month_end_cash_balance
from app.analytics.spending import detect_unusual_transactions
from app.models.transactions import Transaction

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
RECURRING_LOOKAHEAD_DAYS = 7
DUPLICATE_WINDOW_DAYS = 3
DUPLICATE_LOOKBACK_DAYS = 90
UNUSUAL_LOOKBACK_DAYS = 30
STALE_AFTER_DAYS = 14
MAX_DUPLICATES = 3
MAX_UNUSUAL = 3


def _fmt(value: float | None) -> str:
    """Dollar amount for prose, always with cents so alerts read like statements."""
    return f"${(value or 0):,.2f}"


def _alert(kind: str, severity: str, title: str, detail: str, *, route: str,
           amount: float | None = None, when: date | None = None, evidence: dict | None = None) -> dict:
    return {
        "key": f"{kind}:{when.isoformat() if when else ''}:{title}",
        "kind": kind,
        "severity": severity,
        "title": title,
        "detail": detail,
        "amount": money(amount) if amount is not None else None,
        "date": when.isoformat() if when else None,
        "route": route,
        "evidence": evidence or {},
    }


def _budget_alerts(db: Session, household_id, today: date) -> list[dict]:
    metrics = calculate_budget_status(db, household_id, month=today, as_of=today)["metrics"]
    alerts = []
    for row in metrics["budgets"]:
        if row["status"] == "over":
            alerts.append(_alert(
                "budget_over", "high",
                f"{row['name']} is over budget",
                f"Spent {_fmt(row['spent'])} of {_fmt(row['amount'])} this month "
                f"({_fmt(abs(row['remaining']))} over).",
                route="/spending", amount=abs(row["remaining"]), when=today,
                evidence={"budget_id": row["budget_id"], "percent_used": row["percent_used"]},
            ))
        elif row["status"] == "watch":
            alerts.append(_alert(
                "budget_pace", "medium",
                f"{row['name']} is running ahead of pace",
                f"{_fmt(row['spent'])} spent of {_fmt(row['amount'])} with "
                f"{metrics['days_elapsed']} of {metrics['days_in_month']} days gone "
                f"({_fmt(row['pace_delta'])} ahead of pace, projected {_fmt(row['projected_spend'])}).",
                route="/spending", amount=row["pace_delta"], when=today,
                evidence={"budget_id": row["budget_id"], "projected_spend": row["projected_spend"]},
            ))
    return alerts


def _cash_alerts(db: Session, household_id, today: date) -> list[dict]:
    metrics = project_month_end_cash_balance(db, household_id, as_of_date=today)["metrics"]
    projected = metrics["projected_month_end_cash"]
    alerts = []
    if projected is None:
        return alerts
    if projected < 0:
        alerts.append(_alert(
            "cash_shortfall", "high",
            "Projected to run out of cash before month end",
            f"Projected month-end cash is {_fmt(projected)}: {_fmt(metrics['current_cash'])} on hand "
            f"against {_fmt(abs(metrics['expected_expenses_remaining']) - metrics['expected_income_remaining'])} "
            f"of net obligations still to come.",
            route="/cash-planning", amount=projected, when=today,
            evidence={"current_cash": metrics["current_cash"],
                      "upcoming_obligations_total": metrics["upcoming_obligations_total"]},
        ))
    for item in metrics["upcoming_obligations"][:3]:
        due = item.get("next_expected_date")
        if not due:
            continue
        due_date = date.fromisoformat(due)
        days = (due_date - today).days
        if 0 <= days <= RECURRING_LOOKAHEAD_DAYS:
            alerts.append(_alert(
                "bill_due", "medium" if days <= 3 else "low",
                f"{item['name']} is due {due_date.strftime('%b %d')}",
                f"{_fmt(abs(item['expected_amount']))} expected in {days} day(s).",
                route="/cash-planning", amount=abs(item["expected_amount"]), when=due_date,
                evidence={"rule_id": item["rule_id"], "days_until_due": days},
            ))
    return alerts


def _unusual_alerts(db: Session, household_id, today: date) -> list[dict]:
    start = today - timedelta(days=UNUSUAL_LOOKBACK_DAYS)
    metrics = detect_unusual_transactions(
        db, household_id, start_date=start, end_date=today
    )["metrics"]

    rows = []
    for row in metrics.get("unusual_transactions", []):
        std = row.get("baseline_std") or 0
        mean = row.get("baseline_mean") or 0
        row["z_score"] = safe_div((row.get("amount") or 0) - mean, std) if std else None
        rows.append(row)
    rows.sort(key=lambda r: (r["z_score"] or 0), reverse=True)

    alerts = []
    for row in rows[:MAX_UNUSUAL]:
        when = date.fromisoformat(row["posted_date"])
        amount = abs(row["amount"])
        z = row["z_score"]
        alerts.append(_alert(
            "unusual_transaction", "medium",
            f"Unusually large charge at {row.get('payee') or 'a merchant'}",
            f"{_fmt(amount)} is {z:.1f}σ above the usual {_fmt(row['baseline_mean'])} for this "
            f"merchant (threshold {_fmt(row['threshold'])}).",
            route="/transactions", amount=amount, when=when,
            evidence={"transaction_id": row["transaction_id"], "z_score": z},
        ))
    return alerts


def _duplicate_alerts(db: Session, household_id, today: date) -> list[dict]:
    start = today - timedelta(days=DUPLICATE_LOOKBACK_DAYS)
    rows = db.scalars(
        select(Transaction).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start,
            Transaction.posted_date <= today,
            Transaction.status == "posted",
            Transaction.amount < 0,
        ).order_by(Transaction.account_id, Transaction.amount, Transaction.posted_date)
    ).all()

    groups: dict[tuple, list[Transaction]] = defaultdict(list)
    labels: dict[tuple, str] = {}
    for row in rows:
        text = (row.payee or row.original_description or "").strip()
        label_key = text.lower()[:40]
        groups[(row.account_id, float(row.amount), label_key)].append(row)
        labels.setdefault((row.account_id, float(row.amount), label_key), text[:40])

    seen: set[tuple] = set()
    alerts = []
    for (account_id, amount, label_key), items in groups.items():
        label = labels.get((account_id, amount, label_key), label_key)
        items.sort(key=lambda t: t.posted_date)
        for first, second in zip(items, items[1:]):
            if (second.posted_date - first.posted_date).days > DUPLICATE_WINDOW_DAYS:
                continue
            signature = (account_id, amount, first.posted_date, second.posted_date)
            if signature in seen:
                continue
            seen.add(signature)
            alerts.append(_alert(
                "duplicate_charge", "medium",
                f"Possible duplicate charge: {label or 'unnamed merchant'}",
                f"Two charges of {_fmt(abs(amount))} on {first.posted_date} and "
                f"{second.posted_date} — {(second.posted_date - first.posted_date).days} day(s) apart.",
                route="/transactions", amount=abs(amount), when=second.posted_date,
                evidence={"transaction_ids": [str(first.id), str(second.id)], "merchant": label.lower()},
            ))
            break
    alerts.sort(key=lambda a: a["amount"] or 0, reverse=True)
    return alerts[:MAX_DUPLICATES]


def _freshness_alerts(db: Session, household_id, today: date) -> list[dict]:
    latest = db.scalar(
        select(Transaction.posted_date)
        .where(Transaction.household_id == household_id)
        .order_by(Transaction.posted_date.desc())
        .limit(1)
    )
    if latest is None:
        return [_alert(
            "no_transactions", "medium",
            "No transactions imported yet",
            "Pecunia cannot report anything until at least one account has transactions — "
            "import a CSV or connect a bank.",
            route="/import", when=today,
        )]
    days = (today - latest).days
    if days <= STALE_AFTER_DAYS:
        return []
    return [_alert(
        "stale_data", "low",
        f"No transactions in {days} days",
        f"The newest posted transaction is {latest}. If that looks wrong, the import is "
        "probably stale and every figure on the dashboard is out of date.",
        route="/import", when=latest, evidence={"last_transaction": latest.isoformat(), "days": days},
    )]


def _goal_alerts(db: Session, household_id, today: date) -> list[dict]:
    metrics = calculate_goal_progress(db, household_id, as_of=today)["metrics"]
    alerts = []
    for row in metrics["goals"]:
        if row["state"] == "overdue":
            alerts.append(_alert(
                "goal_overdue", "medium",
                f"{row['name']} is past its target date",
                f"{_fmt(row['remaining_amount'])} still missing against a "
                f"{row['target_date']} target.",
                route="/settings", amount=row["remaining_amount"], when=today,
                evidence={"goal_id": row["goal_id"], "state": row["state"]},
            ))
        elif row["state"] == "behind":
            alerts.append(_alert(
                "goal_behind", "low",
                f"{row['name']} needs more saving than it is getting",
                f"Needs {_fmt(row['required_monthly'])}/month; the linked account has averaged "
                f"{_fmt(row['average_monthly_saving'])}/month recently.",
                route="/settings", amount=row["required_monthly"], when=today,
                evidence={"goal_id": row["goal_id"],
                          "required_monthly": row["required_monthly"],
                          "average_monthly_saving": row["average_monthly_saving"]},
            ))
    return alerts


def generate_alerts(db: Session, household_id, *, as_of: date | None = None) -> dict:
    """One pass over every alert rule, sorted by severity and size."""
    today = as_of or today_utc()
    alerts: list[dict] = []
    alerts += _budget_alerts(db, household_id, today)
    alerts += _cash_alerts(db, household_id, today)
    alerts += _freshness_alerts(db, household_id, today)
    alerts += _goal_alerts(db, household_id, today)
    alerts += _unusual_alerts(db, household_id, today)
    alerts += _duplicate_alerts(db, household_id, today)

    alerts.sort(key=lambda a: (SEVERITY_ORDER.get(a["severity"], 9), -(a["amount"] or 0)))
    counts = {level: sum(1 for a in alerts if a["severity"] == level) for level in SEVERITY_ORDER}

    return AnalyticResult(
        name="generate_alerts",
        inputs={"as_of": today.isoformat()},
        date_range={"start": (today - timedelta(days=DUPLICATE_LOOKBACK_DAYS)).isoformat(),
                    "end": today.isoformat()},
        included_accounts=[],
        excluded_accounts=[],
        metrics={
            "alerts": alerts,
            "counts": counts,
            "total": len(alerts),
            "kinds": sorted({a["kind"] for a in alerts}),
        },
        caveats=[
            "Alerts are threshold rules over deterministic analytics, not judgments: each one "
            "states the number that triggered it so it can be checked.",
            f"Duplicate detection only compares identical amounts within "
            f"{DUPLICATE_WINDOW_DAYS} days at the same place, so a genuine double charge a week "
            "apart is not caught.",
            f"'Bill due' alerts use confirmed recurring rules only, and look "
            f"{RECURRING_LOOKAHEAD_DAYS} days ahead.",
            "There is no email or push delivery: the digest is computed on demand and logged "
            "by the daily job.",
        ],
        methodology=(
            "Each rule is evaluated independently against the same analytics the pages use: "
            "budget status, month-end cash projection, confirmed recurring rules, unusual-"
            "transaction z-scores, identical-amount duplicates, import freshness and goal "
            "progress. Alerts are ranked high/medium/low by the rule that produced them, then "
            "by amount."
        ),
    ).as_dict()
