"""One inbox for decisions that need a human: duplicates, uncategorized charges,
refund matches, subscription price changes, and budget/bill alerts.

Everything here is deterministic and idempotent. Item keys are stable across
requests so dismissing an item sticks without storing a copy of the inbox.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.alerts import generate_alerts
from app.analytics.base import today_utc
from app.imports.csv_import import normalize_text
from app.models.planning import TriageDismissal
from app.models.transactions import Transaction
from app.services.category_suggestion import suggest_category
from app.services.subscriptions import list_subscriptions

UNCATEGORIZED_DAYS = 90
UNCATEGORIZED_LIMIT = 12
REFUND_LOOKBACK_DAYS = 120
REFUND_LIMIT = 8
MAX_ALERTS_PER_SECTION = 8


def _action(action_id: str, label: str, kind: str, **kwargs) -> dict:
    return {"id": action_id, "label": label, "kind": kind, **kwargs}


def _matches(a: Transaction, b: Transaction) -> bool:
    if a.merchant_id and b.merchant_id:
        return a.merchant_id == b.merchant_id
    a_text = normalize_text(a.payee or a.original_description or "")
    b_text = normalize_text(b.payee or b.original_description or "")
    a_tokens = {t for t in a_text.split() if len(t) > 2}
    b_tokens = {t for t in b_text.split() if len(t) > 2}
    return bool(a_tokens & b_tokens)


def _uncategorized_items(db: Session, household_id, today: date) -> list[dict]:
    start = today - timedelta(days=UNCATEGORIZED_DAYS)
    rows = db.scalars(
        select(Transaction)
        .where(
            Transaction.household_id == household_id,
            Transaction.category_id.is_(None),
            Transaction.amount < 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.posted_date >= start,
            Transaction.posted_date <= today,
        )
        .order_by(Transaction.posted_date.desc())
        .limit(UNCATEGORIZED_LIMIT)
    ).all()
    items = []
    for txn in rows:
        cat, reason, confidence = suggest_category(
            db,
            household_id,
            payee=txn.payee,
            description=txn.original_description,
            merchant_id=txn.merchant_id,
        )
        label = txn.payee or txn.original_description or "Card purchase"
        actions = [
            _action(
                "dismiss",
                "Not needed",
                "dismiss",
                endpoint="/triage/dismiss",
                method="POST",
                payload={"item_key": f"categorize:{txn.id}", "kind": "categorize"},
            ),
            _action(
                "review",
                "Review transaction",
                "navigate",
                route=f"/transactions?transaction={txn.id}",
            ),
        ]
        if cat is not None:
            actions.insert(
                0,
                _action(
                    "categorize",
                    f"Categorize as {cat.name}",
                    "categorize",
                    endpoint=f"/transactions/{txn.id}",
                    method="PATCH",
                    payload={"category_id": str(cat.id)},
                ),
            )
        items.append(
            {
                "key": f"categorize:{txn.id}",
                "kind": "categorize",
                "section": "categorize",
                "severity": "low",
                "title": label,
                "detail": (
                    f"{abs(float(txn.amount)):.2f} on {txn.posted_date.isoformat()} has no category."
                    + (f" Suggested: {cat.name} ({reason})." if cat else f" {reason}.")
                ),
                "amount": abs(float(txn.amount)),
                "date": txn.posted_date.isoformat(),
                "route": f"/transactions?transaction={txn.id}",
                "actions": actions,
                "suggestion": {
                    "category_id": str(cat.id) if cat else None,
                    "category_name": cat.name if cat else None,
                    "confidence": confidence,
                    "reason": reason,
                },
                "evidence": {"transaction_id": str(txn.id)},
            }
        )
    return items


def _refund_items(db: Session, household_id, today: date) -> list[dict]:
    start = today - timedelta(days=REFUND_LOOKBACK_DAYS)
    incoming = db.scalars(
        select(Transaction)
        .where(
            Transaction.household_id == household_id,
            Transaction.amount > 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.refund_of_id.is_(None),
            Transaction.posted_date >= start,
            Transaction.posted_date <= today,
        )
        .order_by(Transaction.posted_date.desc())
        .limit(40)
    ).all()
    items = []
    for refund in incoming:
        expense_start = refund.posted_date - timedelta(days=REFUND_LOOKBACK_DAYS)
        expenses = db.scalars(
            select(Transaction)
            .where(
                Transaction.household_id == household_id,
                Transaction.amount < 0,
                Transaction.is_transfer.is_(False),
                Transaction.status == "posted",
                Transaction.posted_date >= expense_start,
                Transaction.posted_date <= refund.posted_date,
                Transaction.amount >= -(float(refund.amount) + 0.01),
                Transaction.amount <= -(float(refund.amount) - 0.01),
            )
            .order_by(Transaction.posted_date.desc())
            .limit(10)
        ).all()
        matches = [e for e in expenses if _matches(refund, e)]
        if not matches:
            continue
        expense = matches[0]
        key = f"refund:{refund.id}:{expense.id}"
        items.append(
            {
                "key": key,
                "kind": "refund_match",
                "section": "refunds",
                "severity": "low",
                "title": f"Possible refund from {refund.payee or refund.original_description or 'merchant'}",
                "detail": (
                    f"{abs(float(refund.amount)):.2f} received on {refund.posted_date.isoformat()} "
                    f"matches a charge on {expense.posted_date.isoformat()}. Link it to reduce "
                    "that expense's category spending."
                ),
                "amount": abs(float(refund.amount)),
                "date": refund.posted_date.isoformat(),
                "route": f"/transactions?transaction={refund.id}",
                "actions": [
                    _action(
                        "link",
                        "Link as refund",
                        "link_refund",
                        endpoint=f"/transactions/{refund.id}/link-refund",
                        method="POST",
                        payload={"expense_id": str(expense.id)},
                    ),
                    _action(
                        "dismiss",
                        "Not a refund",
                        "dismiss",
                        endpoint="/triage/dismiss",
                        method="POST",
                        payload={"item_key": key, "kind": "refund_match"},
                    ),
                    _action(
                        "review",
                        "Review both",
                        "navigate",
                        route=f"/transactions?transaction={refund.id}",
                    ),
                ],
                "evidence": {
                    "refund_id": str(refund.id),
                    "expense_id": str(expense.id),
                },
            }
        )
        if len(items) >= REFUND_LIMIT:
            break
    return items


def _subscription_items(db: Session, household_id) -> list[dict]:
    overview = list_subscriptions(db, household_id)
    items = []
    for sub in overview["subscriptions"]:
        if not sub["is_price_increase"]:
            continue
        change = sub["price_increase"] or {}
        key = f"subscription_price:{sub['rule_id']}"
        items.append(
            {
                "key": key,
                "kind": "subscription_price_increase",
                "section": "subscriptions",
                "severity": "medium",
                "title": f"{sub['name']} increased in price",
                "detail": (
                    f"Latest charge {change.get('new_amount')} is up from "
                    f"{change.get('previous_amount')} "
                    f"({round((change.get('change_pct') or 0) * 100, 1)}%)."
                ),
                "amount": change.get("change_amount"),
                "date": change.get("date"),
                "route": "/subscriptions",
                "actions": [
                    _action("review", "Review subscription", "navigate", route="/subscriptions"),
                    _action(
                        "dismiss",
                        "Acknowledge",
                        "dismiss",
                        endpoint="/triage/dismiss",
                        method="POST",
                        payload={"item_key": key, "kind": "subscription_price_increase"},
                    ),
                ],
                "evidence": {"rule_id": sub["rule_id"]},
            }
        )
    metrics = overview["metrics"]
    if metrics["undecided_count"] > 0:
        key = "subscriptions:review"
        items.append(
            {
                "key": key,
                "kind": "subscription_review",
                "section": "subscriptions",
                "severity": "low",
                "title": f"{metrics['undecided_count']} subscription(s) still need a keep/cancel call",
                "detail": (
                    f"Confirmed subscriptions total ${metrics['monthly_total']:.2f}/month "
                    f"(${metrics['yearly_total']:.2f}/year)."
                ),
                "amount": metrics["monthly_total"],
                "date": None,
                "route": "/subscriptions",
                "actions": [
                    _action("review", "Review subscriptions", "navigate", route="/subscriptions"),
                    _action(
                        "dismiss",
                        "Dismiss",
                        "dismiss",
                        endpoint="/triage/dismiss",
                        method="POST",
                        payload={"item_key": key, "kind": "subscription_review"},
                    ),
                ],
                "evidence": {"undecided_count": metrics["undecided_count"]},
            }
        )
    return items[:MAX_ALERTS_PER_SECTION]


def _alert_items(db: Session, household_id, today: date) -> dict[str, list[dict]]:
    metrics = generate_alerts(db, household_id, as_of=today)["metrics"]
    buckets: dict[str, list[dict]] = {
        "duplicates": [],
        "budgets": [],
        "bills": [],
        "other": [],
    }
    for alert in metrics["alerts"]:
        kind = alert["kind"]
        if kind == "duplicate_charge":
            section = "duplicates"
            tx_ids = alert.get("evidence", {}).get("transaction_ids") or []
            route = f"/transactions?transaction={tx_ids[0]}" if tx_ids else "/transactions"
        elif kind in {"budget_over", "budget_pace"}:
            section = "budgets"
            route = "/spending"
        elif kind in {"bill_due", "cash_shortfall"}:
            section = "bills"
            route = "/cash-planning"
        else:
            section = "other"
            route = alert.get("route") or "/"
        if len(buckets[section]) >= MAX_ALERTS_PER_SECTION:
            continue
        buckets[section].append(
            {
                "key": alert["key"],
                "kind": kind,
                "section": section,
                "severity": alert["severity"],
                "title": alert["title"],
                "detail": alert["detail"],
                "amount": alert["amount"],
                "date": alert["date"],
                "route": route,
                "actions": [
                    _action("review", "Open", "navigate", route=route),
                    _action(
                        "dismiss",
                        "Dismiss",
                        "dismiss",
                        endpoint="/triage/dismiss",
                        method="POST",
                        payload={"item_key": alert["key"], "kind": kind},
                    ),
                ],
                "evidence": alert.get("evidence") or {},
            }
        )
    return buckets


SECTION_DEFS = [
    ("duplicates", "Possible duplicates", "Identical charges close together that may be double-billed."),
    ("refunds", "Refund matches", "Incoming money that looks like a refund of an earlier purchase."),
    ("categorize", "Needs a category", "Spending with no category yet, with deterministic suggestions."),
    ("subscriptions", "Subscriptions", "Price increases and undecided keep/cancel choices."),
    ("budgets", "Budget watch", "Budgets over budget or ahead of pace this month."),
    ("bills", "Bills & cash", "Upcoming bills and projected cash shortfalls."),
    ("other", "Other alerts", "Other deterministic alerts worth a look."),
]


def build_triage_inbox(db: Session, household_id: uuid.UUID, *, as_of: date | None = None) -> dict:
    today = as_of or today_utc()
    dismissed_rows = db.scalars(
        select(TriageDismissal).where(TriageDismissal.household_id == household_id)
    ).all()
    dismissed = {row.item_key for row in dismissed_rows}

    alerts = _alert_items(db, household_id, today)
    grouped: dict[str, list[dict]] = {
        "duplicates": alerts["duplicates"],
        "refunds": _refund_items(db, household_id, today),
        "categorize": _uncategorized_items(db, household_id, today),
        "subscriptions": _subscription_items(db, household_id),
        "budgets": alerts["budgets"],
        "bills": alerts["bills"],
        "other": alerts["other"],
    }
    sections = []
    total = 0
    for sec_id, label, description in SECTION_DEFS:
        visible = [item for item in grouped[sec_id] if item["key"] not in dismissed]
        if visible:
            total += len(visible)
        sections.append(
            {
                "id": sec_id,
                "label": label,
                "description": description,
                "count": len(visible),
                "items": visible,
            }
        )
    return {
        "generated_at": today.isoformat(),
        "total": total,
        "dismissed_count": len(dismissed),
        "sections": sections,
    }


def dismiss_item(
    db: Session, household_id: uuid.UUID, *, item_key: str, kind: str
) -> dict:
    existing = db.scalar(
        select(TriageDismissal).where(
            TriageDismissal.household_id == household_id,
            TriageDismissal.item_key == item_key,
        )
    )
    if existing is None:
        db.add(TriageDismissal(household_id=household_id, item_key=item_key, kind=kind))
        db.commit()
    return {"dismissed": True, "item_key": item_key}
