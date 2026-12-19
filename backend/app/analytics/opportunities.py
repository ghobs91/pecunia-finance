"""Savings opportunities: where the ledger says money could be freed up.

Every row here is derived from transactions, never from a benchmark we do not
have. Each opportunity carries the evidence that produced it and a stated
scenario, so the UI and the LLM can present it as "if you did X, this is the
arithmetic" rather than as advice.

Two totals are reported:

* ``potential_annual_conservative`` — no double counting. Overlapping
  subscriptions contribute their group's savings once, not once per service.
* ``potential_annual_full`` — the sum if every individual subscription were
  cancelled and every scenario fully realised. This is an upper bound.
"""

from __future__ import annotations

import re
from datetime import date
from statistics import median

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    money,
    month_key,
    safe_div,
    scope_accounts,
    today_utc,
)
from app.analytics.cashflow import calculate_cash_flow
from app.analytics.spending import spending_by_category
from app.models.transactions import Merchant, Transaction
from app.services.recurring import infer_frequency

# Cadence → charges per month, so a weekly gym or annual domain is comparable.
_CHARGES_PER_MONTH = {
    "weekly": 52 / 12,
    "biweekly": 26 / 12,
    "monthly": 1.0,
    "quarterly": 1 / 3,
    "annually": 1 / 12,
    "annual": 1 / 12,
}


# A recurring charge in a non-essential category is a discretionary commitment:
# cancelling it is a decision, not a hardship. Essential categories (rent,
# groceries, insurance) are never listed here.
def _is_discretionary(is_essential: bool) -> bool:
    return not is_essential


_FEE_PATTERN = re.compile(
    r"\b(annual fee|service fee|service charge|maintenance fee|atm fee|atm surcharge|"
    r"overdraft|nsf fee|late fee|interest charge|finance charge|convenience fee|"
    r"monthly fee|account fee)\b",
    re.IGNORECASE,
)


def _component_key(transaction) -> str:
    return str(transaction.merchant_id) if transaction.merchant_id else f"payee:{transaction.payee}"


def _merchant_names(db: Session, household_id) -> dict[str, str]:
    rows = db.scalars(select(Merchant).where(Merchant.household_id == household_id)).all()
    return {str(m.id): m.name for m in rows}


def _commitments(db: Session, household_id, start: date, end: date) -> list[dict]:
    """Recurring commitments, tolerant of a price change.

    detect_recurring_expenses uses the coefficient of variation over the whole
    history, so a subscription that raised its price stops looking recurring.
    This local pass requires six stable months and then judges only the three
    most recent charges, which is what someone would actually cancel today.
    """
    txns = db.scalars(
        select(Transaction).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.amount < 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
        )
    ).all()
    names = _merchant_names(db, household_id)
    groups: dict[str, list] = {}
    for txn in txns:
        groups.setdefault(_component_key(txn), []).append(txn)

    out: list[dict] = []
    for key, group in groups.items():
        months = {month_key(t.posted_date) for t in group}
        if len(months) < 6:
            continue
        ordered = sorted(group, key=lambda t: t.posted_date)
        recent = ordered[-3:]
        amounts = [abs(float(t.amount)) for t in recent]
        typical = median(amounts)
        if typical < 1:
            continue
        # The last three charges must be stable within 15%, which keeps
        # groceries and shopping out while allowing one price increase.
        if max(abs(a - typical) / typical for a in amounts) > 0.15:
            continue
        if len(ordered) > len(months) * 2:
            continue
        frequency = infer_frequency([t.posted_date for t in ordered])
        if frequency not in ("monthly", "quarterly", "annually"):
            continue
        latest = ordered[-1]
        category_id = str(latest.category_id) if latest.category_id else None
        name = names.get(key, latest.payee or "Recurring charge")
        out.append(
            {
                "merchant_id": key if not key.startswith("payee:") else None,
                "name": name,
                "category_id": category_id,
                "frequency": frequency,
                "typical_amount": round(typical, 2),
                "per_month": round(typical * _CHARGES_PER_MONTH.get(frequency, 1.0), 2),
                "distinct_months": len(months),
                "transaction_count": len(ordered),
                "last_date": latest.posted_date.isoformat(),
                "first_amount": round(abs(float(ordered[0].amount)), 2),
                "price_changed": abs(abs(float(ordered[0].amount)) - typical) / typical > 0.05,
                "source": "local",
            }
        )
    return out


def identify_savings_opportunities(db: Session, household_id, *, lookback_months: int = 12) -> dict:
    """Quantify concrete, evidence-backed ways to reduce recurring spending."""
    today = today_utc()
    month_start = today.replace(day=1)
    end = month_start - relativedelta(days=1)
    start = (end - relativedelta(months=lookback_months - 1)).replace(day=1)
    prev_end = start - relativedelta(days=1)
    prev_start = (prev_end - relativedelta(months=lookback_months - 1)).replace(day=1)

    included, excluded = scope_accounts(db, household_id)
    spending = spending_by_category(db, household_id, start_date=start, end_date=end)
    categories = {
        str(r["category_id"]): r for r in spending["metrics"]["categories"] if r["category_id"]
    }
    total_spending = spending["metrics"]["total_spending"] or 0.0

    essential_total = sum(
        r["total"] for r in spending["metrics"]["categories"] if r.get("is_essential")
    )
    discretionary_total = total_spending - essential_total
    months_observed = max(
        1,
        min(
            lookback_months,
            int(
                calculate_cash_flow(db, household_id, start_date=start, end_date=end)[
                    "metrics"
                ].get("months_with_data")
                or 1
            ),
        ),
    )
    monthly_spending = total_spending / months_observed
    monthly_essential = essential_total / months_observed
    monthly_discretionary = discretionary_total / months_observed

    opportunities: list[dict] = []
    candidates = _commitments(db, household_id, start, end)

    # ---- Recurring discretionary charges -------------------------------------
    recurring_groups: dict[str, list[dict]] = {}
    for cand in candidates:
        category = categories.get(str(cand.get("category_id"))) if cand.get("category_id") else None
        category_name = category["category_name"] if category else "Uncategorized"
        is_essential = bool(category and category.get("is_essential"))
        if not _is_discretionary(is_essential):
            continue
        frequency = cand["frequency"]
        per_month = float(cand["per_month"])
        if per_month < 1.0:
            continue
        evidence = [
            f"Recurring charge seen in {cand['distinct_months']} of the last "
            f"{lookback_months} months ({cand['transaction_count']} transactions).",
            f"Most recent charge ${cand['typical_amount']:.2f} at a {frequency} cadence "
            f"(about ${per_month:.2f}/mo).",
            f"Most recent charge on {cand['last_date']}.",
        ]
        if cand.get("price_changed"):
            evidence.append(
                f"The amount changed from ${cand['first_amount']:.2f} to "
                f"${cand['typical_amount']:.2f} over the window, so the recent price is "
                "used rather than the 12-month average."
            )
        row = {
            "id": f"subscription:{cand.get('merchant_id') or cand.get('name')}",
            "kind": "subscription_review",
            "title": f"{cand.get('name') or 'Recurring charge'} — ${per_month:,.2f}/mo",
            "category": category_name,
            "merchant": cand.get("name"),
            "merchant_id": str(cand.get("merchant_id")) if cand.get("merchant_id") else None,
            "frequency": frequency,
            "current_monthly": money(per_month),
            "current_annual": money(per_month * 12),
            "potential_monthly": money(per_month),
            "potential_annual": money(per_month * 12),
            "confidence": "high" if cand["distinct_months"] >= 9 else "medium",
            "evidence": evidence,
            "scenario": (
                "Cancel this charge, or downgrade to a cheaper tier. Recoverable amount "
                "assumes the current cadence continues for 12 months."
            ),
            "is_estimate": True,
            "group": category_name,
            "category_key": str(cand.get("category_id") or category_name),
        }
        opportunities.append(row)
        recurring_groups.setdefault(category_name, []).append(row)

    # ---- Overlapping services in one category --------------------------------
    # Keep the cheapest option and price the rest as the recoverable amount, so
    # the conservative total does not count the same money twice.
    for group_name, rows in recurring_groups.items():
        if len(rows) < 2:
            continue
        ordered = sorted(rows, key=lambda r: r["current_monthly"])
        keep = ordered[0]
        recoverable = sum(r["current_monthly"] for r in ordered[1:])
        if recoverable < 5:
            continue
        for row in ordered:
            row["overlap_group"] = group_name
            row["counts_toward_total"] = False
        opportunities.append(
            {
                "id": f"overlap:{group_name}",
                "kind": "overlapping_subscriptions",
                "category_key": rows[0].get("category_key"),
                "title": f"{len(rows)} overlapping charges in {group_name} — "
                f"${recoverable:,.2f}/mo recoverable",
                "category": group_name,
                "merchant": None,
                "merchant_id": None,
                "frequency": "monthly",
                "current_monthly": money(sum(r["current_monthly"] for r in rows)),
                "current_annual": money(sum(r["current_annual"] for r in rows)),
                "potential_monthly": money(recoverable),
                "potential_annual": money(recoverable * 12),
                "confidence": "medium",
                "evidence": [
                    f"{len(rows)} separate recurring charges share the category {group_name}: "
                    + ", ".join(f"{r['merchant']} ${r['current_monthly']:.2f}/mo" for r in ordered)
                    + ".",
                    f"Keeping only the cheapest ({keep['merchant']}) frees ${recoverable:.2f}/mo.",
                ],
                "scenario": (
                    "Consolidate to one service in this category. This is an option, not a "
                    "recommendation: the services may not be interchangeable."
                ),
                "is_estimate": True,
                "counts_toward_total": True,
                "group": group_name,
            }
        )

    # ---- Categories that grew year over year --------------------------------
    prior = spending_by_category(db, household_id, start_date=prev_start, end_date=prev_end)
    prior_by_category = {
        str(r["category_id"]): r["total"]
        for r in prior["metrics"]["categories"]
        if r["category_id"]
    }
    for key, row in categories.items():
        if row.get("is_essential"):
            continue
        before = prior_by_category.get(key, 0.0)
        after = row["total"]
        delta = after - before
        pct = safe_div(delta, before) if before else None
        if delta < 120 or (pct is not None and pct < 0.15):
            continue
        opportunities.append(
            {
                "id": f"growth:{key}",
                "kind": "spending_growth",
                "category_key": key,
                "title": f"{row['category_name']} is up ${delta:,.0f}/yr",
                "category": row["category_name"],
                "merchant": None,
                "merchant_id": None,
                "frequency": "annual",
                "current_monthly": money(after / 12),
                "current_annual": money(after),
                "potential_monthly": money(delta / 12),
                "potential_annual": money(delta),
                "confidence": "medium" if before > 0 else "low",
                "evidence": [
                    f"Trailing 12 months: ${after:,.2f}; prior 12 months: ${before:,.2f}.",
                    f"Change: ${delta:,.2f} ({pct * 100:.1f}%)."
                    if pct is not None
                    else f"Change: ${delta:,.2f} (no prior spending to compare).",
                ],
                "scenario": (
                    "Return this category to its prior 12-month level. The saving is the "
                    "difference, not a claim that every dollar is avoidable."
                ),
                "is_estimate": True,
                "counts_toward_total": True,
                "group": row["category_name"],
            }
        )

    # ---- Fees the bank or a merchant charged --------------------------------
    fee_txns = db.scalars(
        select(Transaction).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start,
            Transaction.posted_date <= end,
            Transaction.amount < 0,
            Transaction.is_transfer.is_(False),
        )
    ).all()
    fee_total = 0.0
    fee_hits: list[dict] = []
    for txn in fee_txns:
        text = " ".join(filter(None, [txn.payee, txn.original_description]))
        match = _FEE_PATTERN.search(text or "")
        if not match:
            continue
        amount = abs(float(txn.amount))
        fee_total += amount
        fee_hits.append(
            {
                "date": txn.posted_date.isoformat(),
                "amount": money(amount),
                "description": text.strip(),
                "matched": match.group(0),
            }
        )
    if fee_total >= 5:
        fee_hits.sort(key=lambda r: r["date"], reverse=True)
        opportunities.append(
            {
                "id": "fees:bank",
                "kind": "fees",
                "category_key": "fees",
                "title": f"${fee_total:,.2f} in fees over {lookback_months} months",
                "category": "Fees",
                "merchant": None,
                "merchant_id": None,
                "frequency": "annual",
                "current_monthly": money(fee_total / 12),
                "current_annual": money(fee_total),
                "potential_monthly": money(fee_total / 12),
                "potential_annual": money(fee_total),
                "confidence": "high",
                "evidence": [
                    f"{len(fee_hits)} transactions matched a fee description, totalling "
                    f"${fee_total:,.2f}.",
                    "Most recent: "
                    + "; ".join(
                        f"{h['date']} {h['description'][:60]} (${h['amount']:.2f})"
                        for h in fee_hits[:3]
                    ),
                ],
                "scenario": (
                    "Fees are avoidable by changing account behaviour or provider. Some "
                    "fees (e.g. a planned wire) may be worth their cost; review each."
                ),
                "is_estimate": False,
                "counts_toward_total": True,
                "group": "Fees",
                "transactions": fee_hits[:20],
            }
        )

    # ---- High-frequency discretionary categories ----------------------------
    for key, row in sorted(
        categories.items(), key=lambda kv: kv[1]["transaction_count"], reverse=True
    )[:3]:
        if row.get("is_essential") or row["transaction_count"] < 24:
            continue
        average_ticket = row["total"] / row["transaction_count"] if row["transaction_count"] else 0
        if average_ticket < 5:
            continue
        scenario_units = 2 * 12  # two fewer purchases per month for a year
        potential = average_ticket * scenario_units
        opportunities.append(
            {
                "id": f"frequency:{key}",
                "kind": "purchase_frequency",
                "category_key": key,
                "title": f"{row['category_name']}: ${average_ticket:,.2f} average, "
                f"{row['transaction_count']} purchases",
                "category": row["category_name"],
                "merchant": None,
                "merchant_id": None,
                "frequency": "per purchase",
                "current_monthly": money(row["total"] / 12),
                "current_annual": money(row["total"]),
                "potential_monthly": money(potential / 12),
                "potential_annual": money(potential),
                "confidence": "low",
                "evidence": [
                    f"{row['transaction_count']} purchases totalling ${row['total']:,.2f} "
                    f"over {lookback_months} months.",
                    f"Average purchase: ${average_ticket:,.2f}.",
                ],
                "scenario": (
                    "Illustration only: two fewer purchases per month at the current average "
                    "ticket. This is arithmetic on your own habits, not a spending target."
                ),
                "is_estimate": True,
                "counts_toward_total": True,
                "group": row["category_name"],
            }
        )

    # ---- Totals --------------------------------------------------------------
    # Conservative = one action per category: the largest single recoverable
    # amount among that category's rows. That prevents "cancel the subscription"
    # and "return the category to last year's level" from being added together.
    # Full = every row's amount, which is an upper bound and can overlap.
    by_category: dict[str, list[dict]] = {}
    for row in opportunities:
        if row["kind"] == "subscription_review" and not row.get("counts_toward_total", True):
            # Grouped subscriptions are represented by their group row.
            continue
        by_category.setdefault(row.get("category_key") or row["kind"], []).append(row)
    attributed = [max(rows, key=lambda r: r["potential_annual"]) for rows in by_category.values()]
    attributed_ids = {row["id"] for row in attributed}
    for row in opportunities:
        row["counted_toward_total"] = row["id"] in attributed_ids
    conservative_total = sum(row["potential_annual"] for row in attributed)
    full_total = sum(
        row["potential_annual"]
        for row in opportunities
        if row["kind"] != "overlapping_subscriptions"
    )

    cash_flow = calculate_cash_flow(db, household_id, start_date=start, end_date=end)
    annual_income = cash_flow["metrics"]["income"] or 0.0
    annual_expenses = abs(cash_flow["metrics"]["expenses"] or 0.0)
    savings_rate = (
        safe_div(annual_income - annual_expenses, annual_income) if annual_income else None
    )

    # by_kind attributes the conservative total, so the kind totals add up to it.
    by_kind: dict[str, dict] = {}
    for row in attributed:
        bucket = by_kind.setdefault(
            row["kind"], {"kind": row["kind"], "count": 0, "potential_annual": 0.0}
        )
        bucket["count"] += 1
        bucket["potential_annual"] += row["potential_annual"]
    by_kind_rows = [
        {**row, "potential_annual": money(row["potential_annual"])}
        for row in sorted(by_kind.values(), key=lambda r: r["potential_annual"], reverse=True)
    ]

    opportunities.sort(key=lambda r: r["potential_annual"], reverse=True)

    caveats = [
        "Recurring charges require at least three distinct months of history and a "
        "stable amount; newer or irregular commitments are not listed.",
        "Potential savings are arithmetic on your own transactions under a stated "
        "scenario. They are not recommendations and do not assume you want to cut anything.",
        "The conservative total counts overlapping subscriptions once; the full total "
        "counts every subscription individually and is an upper bound.",
        "Spending is measured over complete months only; the current partial month is excluded.",
        *spending["caveats"],
    ]

    return AnalyticResult(
        name="identify_savings_opportunities",
        inputs={
            "lookback_months": lookback_months,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "comparison_start_date": prev_start.isoformat(),
            "comparison_end_date": prev_end.isoformat(),
        },
        date_range={"start": start.isoformat(), "end": end.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "months_observed": months_observed,
            "monthly_spending": money(monthly_spending),
            "monthly_essential": money(monthly_essential),
            "monthly_discretionary": money(monthly_discretionary),
            "discretionary_share": money(safe_div(monthly_discretionary, monthly_spending), 4)
            if monthly_spending
            else None,
            "annual_income": money(annual_income),
            "savings_rate": money(savings_rate, 4) if savings_rate is not None else None,
            "opportunity_count": len(opportunities),
            "potential_monthly_conservative": money(conservative_total / 12),
            "potential_annual_conservative": money(conservative_total),
            "potential_monthly_full": money(full_total / 12),
            "potential_annual_full": money(full_total),
            "projected_savings_rate_conservative": (
                money(
                    safe_div(annual_income - annual_expenses + conservative_total, annual_income), 4
                )
                if annual_income
                else None
            ),
            "by_kind": by_kind_rows,
            "opportunities": opportunities,
        },
        caveats=caveats,
        methodology=(
            "Recurring discretionary charges come from detect_recurring_expenses and are "
            "annualised by cadence. Category growth compares the trailing 12 complete "
            "months with the 12 months before it. Fees are transactions whose payee or "
            "description matches a fee phrase. Purchase frequency is an explicit "
            "'two fewer per month' scenario at the observed average ticket. Totals are "
            "sums of those stated scenarios."
        ),
    ).as_dict()
