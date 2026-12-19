"""Spending analytics: categories, merchants, trends, growth, concentration,
unusual transactions, and essential-spend calculations."""

from datetime import date

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    is_complete_month,
    money,
    month_key,
    previous_period,
    previous_year_period,
    safe_div,
    scope_accounts,
    today_utc,
)
from app.imports.csv_import import normalize_text
from app.models.transactions import Category, Merchant, Transaction, TransactionSplit
from app.services.card_payments import (
    card_coverage_note,
    format_amount,
    uncovered_card_payments,
)


def _expense_query(
    db: Session,
    household_id,
    start_date: date,
    end_date: date,
    included_ids,
    *,
    exclude_category_ids: set | None = None,
    exclude_merchant_ids: set | None = None,
):
    # Transfer-kind categories are never expenses, even when the import did not
    # flag the row `is_transfer` (a brokerage statement's ETF purchases, for
    # example). Categorising a merchant as Investments must move its money out
    # of the spending side everywhere this query is used.
    transfer_category_ids = select(Category.id).where(Category.kind == "transfer")
    stmt = select(Transaction).where(
        Transaction.household_id == household_id,
        Transaction.posted_date >= start_date,
        Transaction.posted_date <= end_date,
        Transaction.amount < 0,
        Transaction.is_transfer.is_(False),
        Transaction.status == "posted",
        Transaction.account_id.in_(included_ids),
        Transaction.category_id.is_(None) | Transaction.category_id.notin_(transfer_category_ids),
    )
    if exclude_category_ids:
        stmt = stmt.where(Transaction.category_id.notin_(exclude_category_ids))
    if exclude_merchant_ids:
        stmt = stmt.where(
            (Transaction.merchant_id.is_(None))
            | (Transaction.merchant_id.notin_(exclude_merchant_ids))
        )
    return db.scalars(stmt).all()


def _effective_splits(db: Session, txn) -> list[tuple[str | None, float]]:
    """Category allocations for a transaction: splits when present, else its category."""
    if txn.category_id is None and not txn.id:
        return [("uncategorized", float(txn.amount))]
    splits = db.scalars(
        select(TransactionSplit).where(TransactionSplit.transaction_id == txn.id)
    ).all()
    if splits:
        return [
            (str(s.category_id) if s.category_id else "uncategorized", float(s.amount))
            for s in splits
        ]
    return [(str(txn.category_id) if txn.category_id else "uncategorized", float(txn.amount))]


def _category_names(db: Session, household_id) -> dict[str, dict]:
    rows = db.scalars(select(Category).where(Category.household_id == household_id)).all()
    return {
        str(c.id): {
            "id": str(c.id),
            "name": c.name,
            "kind": c.kind,
            "is_essential": c.is_essential,
        }
        for c in rows
    }


def _merchant_names(db: Session, household_id) -> dict[str, str]:
    rows = db.scalars(select(Merchant).where(Merchant.household_id == household_id)).all()
    return {str(m.id): m.name for m in rows}



def _linked_refunds(db: Session, household_id, start_date: date, end_date: date, included_ids):
    """Posted incoming transactions explicitly linked to an expense (refund_of_id)."""
    rows = db.scalars(
        select(Transaction).where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= start_date,
            Transaction.posted_date <= end_date,
            Transaction.amount > 0,
            Transaction.is_transfer.is_(False),
            Transaction.status == "posted",
            Transaction.refund_of_id.is_not(None),
            Transaction.account_id.in_(included_ids),
        )
    ).all()
    pairs = []
    for refund in rows:
        original = db.get(Transaction, refund.refund_of_id)
        if original is not None and original.household_id == household_id:
            pairs.append((refund, original))
    return pairs


def _refund_by_category(db: Session, refund, original, amount: float, totals: dict, essential_totals: dict, cats: dict):
    alloc = _effective_splits(db, original)
    weight = sum(abs(a) for _, a in alloc) or 1.0
    for cat_id, signed in alloc:
        share = abs(signed) / weight
        reduction = amount * share
        totals[cat_id] = totals.get(cat_id, 0.0) - reduction
        if cat_id in cats and cats[cat_id]["is_essential"]:
            essential_totals[cat_id] = essential_totals.get(cat_id, 0.0) - reduction


def spending_by_category(db: Session, household_id, *, start_date: date, end_date: date) -> dict:
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    included, excluded = scope_accounts(db, household_id)
    txns = _expense_query(db, household_id, start_date, end_date, [a.id for a in included])
    cats = _category_names(db, household_id)

    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    essential_totals: dict[str, float] = {}
    for txn in txns:
        for cat_id, amt in _effective_splits(db, txn):
            key = cat_id
            # Raw amounts are negative; report unsigned spending.
            totals[key] = totals.get(key, 0.0) - amt
            counts[key] = counts.get(key, 0) + 1
            if cat_id in cats and cats[cat_id]["is_essential"]:
                essential_totals[key] = essential_totals.get(key, 0.0) - amt

    # Linked refunds reduce the spending of the original expense's category.
    for refund, original in _linked_refunds(
        db, household_id, start_date, end_date, [a.id for a in included]
    ):
        _refund_by_category(
            db, refund, original, float(refund.amount), totals, essential_totals, cats
        )

    grand = sum(totals.values())
    essential_total = sum(
        total
        for key, total in totals.items()
        if cats.get(key, {}).get("is_essential", False)
    )
    non_essential_total = grand - essential_total
    rows = []
    for key, total in sorted(totals.items(), key=lambda kv: kv[1]):
        meta = cats.get(key, {"name": "Uncategorized", "kind": "expense", "is_essential": False})
        is_essential = bool(meta.get("is_essential", False))
        rows.append(
            {
                "category_id": key if key != "uncategorized" else None,
                "category_name": meta["name"],
                "is_essential": is_essential,
                "category_group": "essential" if is_essential else "non_essential",
                "total": money(total),
                "transaction_count": counts[key],
                "share_of_spending": money(safe_div(total, grand), 4),
                "essential_share": money(safe_div(essential_totals.get(key, 0.0), total), 4),
            }
        )

    caveats = list(_period_caveats(start_date, end_date, len(txns)))
    has_essential_categories = any(
        cats.get(key, {}).get("is_essential", False) for key in totals
    )
    if grand > 0.005 and not has_essential_categories:
        caveats.append(
            "No spending categories in this period are marked essential, so all spending "
            "is shown as non-essential. Mark categories as essential in Settings → "
            "Categories to split the report."
        )

    return AnalyticResult(
        name="spending_by_category",
        inputs={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "total_spending": money(grand),
            "essential_spending": money(essential_total),
            "non_essential_spending": money(non_essential_total),
            "essential_share": money(safe_div(essential_total, grand), 4),
            "non_essential_share": money(safe_div(non_essential_total, grand), 4),
            "categories": rows,
        },
        caveats=caveats,
        methodology=(
            "Spending is the sum of negative posted, non-transfer transactions grouped by "
            "category. Split transactions are attributed per split; uncategorized "
            "transactions appear as 'Uncategorized'. Totals are unsigned (positive) even "
            "though raw transaction amounts are negative. Incoming transactions the "
            "household linked to an earlier expense reduce that expense's category. "
            "Spending is first split into essential and non-essential using each "
            "category's essential flag; uncategorized spending is treated as "
            "non-essential."
        ),
    ).as_dict()


def spending_by_merchant(
    db: Session,
    household_id,
    *,
    start_date: date,
    end_date: date,
    category_id=None,
    limit: int = 25,
) -> dict:
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    included, excluded = scope_accounts(db, household_id)
    txns = _expense_query(db, household_id, start_date, end_date, [a.id for a in included])
    if category_id:
        txns = [t for t in txns if str(t.category_id) == str(category_id)]
    mnames = _merchant_names(db, household_id)

    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    payee_keys: set[str] = set()
    for txn in txns:
        if txn.merchant_id:
            key = str(txn.merchant_id)
        else:
            key = f"payee:{txn.payee or 'unknown'}"
            payee_keys.add(key)
        # Raw amounts are negative; report unsigned spending.
        totals[key] = totals.get(key, 0.0) - float(txn.amount)
        counts[key] = counts.get(key, 0) + 1

    # Linked refunds reduce the original merchant's spending.
    for refund, original in _linked_refunds(
        db, household_id, start_date, end_date, [a.id for a in included]
    ):
        if category_id:
            orig_cats = {cid for cid, _ in _effective_splits(db, original)}
            if str(category_id) not in orig_cats:
                continue
        key = str(original.merchant_id) if original.merchant_id else f"payee:{original.payee or 'unknown'}"
        totals[key] = totals.get(key, 0.0) - float(refund.amount)

    grand = sum(totals.values())
    rows = []
    for key, total in sorted(totals.items(), key=lambda kv: kv[1])[:limit]:
        if key in payee_keys:
            name = f"{key.split(':', 1)[1]} (uncategorized payee)"
            merchant_id = None
        else:
            name = mnames.get(key, "Unknown merchant")
            merchant_id = key
        rows.append(
            {
                "merchant_id": merchant_id,
                "merchant_name": name,
                "total": money(total),
                "transaction_count": counts[key],
                "share_of_spending": money(safe_div(total, grand), 4),
            }
        )

    return AnalyticResult(
        name="spending_by_merchant",
        inputs={
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "category_id": str(category_id) if category_id else None,
            "limit": limit,
        },
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={"total_spending": money(grand), "merchants": rows, "limit": limit},
        caveats=_period_caveats(start_date, end_date, len(txns)),
        methodology=(
            "Spending grouped by merchant; transactions without a linked merchant are "
            "grouped by their payee string and marked as uncategorized payees, net of "
            "linked refunds against the original merchant."
        ),
    ).as_dict()


def category_trend(db: Session, household_id, *, category_id, months: int = 12) -> dict:
    end = today_utc().replace(day=1)  # start of current month
    start = (end - relativedelta(months=months - 1)).replace(day=1)
    included, excluded = scope_accounts(db, household_id)
    txns = _expense_query(db, household_id, start, today_utc(), [a.id for a in included])
    txns = [t for t in txns if str(t.category_id) == str(category_id)]

    monthly: dict[str, float] = {}
    for txn in txns:
        # Unsigned spending.
        monthly[month_key(txn.posted_date)] = monthly.get(month_key(txn.posted_date), 0.0) - float(
            txn.amount
        )
    for refund, original in _linked_refunds(
        db, household_id, start, today_utc(), [a.id for a in included]
    ):
        if str(category_id) in {cid for cid, _ in _effective_splits(db, original)}:
            k = month_key(refund.posted_date)
            monthly[k] = monthly.get(k, 0.0) - float(refund.amount)

    current_month = month_key(today_utc())
    series = []
    cur = start
    while cur <= today_utc().replace(day=1):
        key = month_key(cur)
        series.append(
            {
                "month": key,
                "total": money(monthly.get(key, 0.0)),
                "is_partial": key == current_month,
            }
        )
        cur = (cur + relativedelta(months=1)).replace(day=1)

    # MoM: compare the two most recent complete months.
    complete = [s for s in series if not s["is_partial"]]
    mom = None
    if len(complete) >= 2:
        prev, curr = complete[-2]["total"], complete[-1]["total"]
        mom = {
            "current_month": complete[-1]["month"],
            "previous_month": complete[-2]["month"],
            "current": curr,
            "previous": prev,
            "delta": money(curr - prev),
            "pct_change": money(safe_div(curr - prev, prev), 4) if prev else None,
        }

    return AnalyticResult(
        name="category_trend",
        inputs={"category_id": str(category_id), "months": months},
        date_range={"start": start.isoformat(), "end": today_utc().isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={"series": series, "month_over_month": mom},
        caveats=[
            "The current month is partial and is flagged; month-over-month uses only "
            "complete months."
        ],
        methodology=(
            "Monthly totals for one category over the trailing N months. Partial months "
            "are never compared as complete months."
        ),
    ).as_dict()


def _period_caveats(start: date, end: date, txn_count: int) -> list[str]:
    caveats = []
    if not is_complete_month(start, end):
        caveats.append(
            f"Period {start.isoformat()}..{end.isoformat()} is not a complete calendar month(s); "
            "comparisons against other periods are labeled accordingly."
        )
    if txn_count == 0:
        caveats.append("No matching transactions in the period.")
    return caveats


def spending_category_merchant_flows(
    db: Session, household_id, *, start_date: date, end_date: date, limit: int = 200
) -> dict:
    """Spending flows between categories and merchants/payees.

    One row per (category, merchant) pair with unsigned totals. Feeds the
    Sankey visualizations on the Spending page (Category -> Merchant).
    Transfers are excluded; splits attribute each portion to the
    transaction's merchant.
    """
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    included, excluded = scope_accounts(db, household_id)
    txns = _expense_query(db, household_id, start_date, end_date, [a.id for a in included])
    cats = _category_names(db, household_id)
    mnames = _merchant_names(db, household_id)

    flows: dict[tuple[str | None, str], dict] = {}
    for txn in txns:
        merchant_key = (
            str(txn.merchant_id) if txn.merchant_id else f"payee:{txn.payee or 'unknown'}"
        )
        merchant_label = (
            mnames.get(str(txn.merchant_id), "Unknown merchant")
            if txn.merchant_id
            else f"{txn.payee or 'unknown'} (uncategorized payee)"
        )
        for cat_id, amt in _effective_splits(db, txn):
            key = (cat_id, merchant_key)
            entry = flows.setdefault(
                key,
                {
                    "category_id": cat_id if cat_id != "uncategorized" else None,
                    "category_name": cats.get(cat_id, {}).get("name", "Uncategorized"),
                    "merchant_id": str(txn.merchant_id) if txn.merchant_id else None,
                    "merchant_name": merchant_label,
                    "total": 0.0,
                    "transaction_count": 0,
                },
            )
            entry["total"] -= amt  # unsigned
            entry["transaction_count"] += 1

    rows = sorted(flows.values(), key=lambda r: r["total"], reverse=True)[:limit]
    for row in rows:
        row["total"] = money(row["total"])
    grand = sum(r["total"] for r in rows)
    excluded = uncovered_card_payments(
        db, household_id=household_id, start=start_date, end=end_date
    )

    return AnalyticResult(
        name="spending_category_merchant_flows",
        inputs={
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "limit": limit,
        },
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "total_spending": money(grand),
            "flows": rows,
            "truncated": len(flows) > limit,
        },
        caveats=[
            *_period_caveats(start_date, end_date, len(txns)),
            *(
                [
                    f"{format_amount(excluded['total'])} of card payments is excluded from spending "
                    f"with no "
                    f"purchases to replace it: {card_coverage_note(excluded, limit=3)}. A payment to "
                    "a card is a transfer, never spending; importing the card's own transactions is "
                    "what counts."
                ]
                if excluded["total"] > 0.005
                else []
            ),
            "Only the top flows by total are returned; set a higher limit for the full set.",
        ],
        methodology=(
            "Expense transactions are grouped by (category, merchant). Split "
            "transactions attribute each split amount to the transaction's merchant. "
            "Totals are unsigned; transfers are excluded, so credit-card payments do "
            "not appear here — their card charges do."
        ),
    ).as_dict()


def identify_spending_growth(
    db: Session,
    household_id,
    *,
    start_date: date,
    end_date: date,
    comparison_range: str = "previous_period",
) -> dict:
    """Fastest-growing categories and merchants: current period vs comparison period."""
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    if comparison_range == "previous_year":
        c_start, c_end = previous_year_period(start_date, end_date)
    else:
        c_start, c_end = previous_period(start_date, end_date)

    included, excluded = scope_accounts(db, household_id)
    current = spending_by_category(db, household_id, start_date=start_date, end_date=end_date)
    prev = spending_by_category(db, household_id, start_date=c_start, end_date=c_end)
    cur_cats = {
        r["category_id"]: r["total"] for r in current["metrics"]["categories"] if r["category_id"]
    }
    prev_cats = {
        r["category_id"]: r["total"] for r in prev["metrics"]["categories"] if r["category_id"]
    }
    cat_names = {r["category_id"]: r["category_name"] for r in current["metrics"]["categories"]}

    growth = []
    for cid, total in cur_cats.items():
        p = prev_cats.get(cid, 0.0)
        growth.append(
            {
                "category_id": cid,
                "category_name": cat_names.get(cid),
                "current": money(total),
                "comparison": money(p),
                "delta": money(total - p),
                "pct_change": money(safe_div(total - p, p), 4) if p else None,
            }
        )
    growth.sort(key=lambda r: r["delta"], reverse=True)

    return AnalyticResult(
        name="identify_spending_growth",
        inputs={
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "comparison_range": comparison_range,
        },
        date_range={
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
            "comparison_start": c_start.isoformat(),
            "comparison_end": c_end.isoformat(),
        },
        included_accounts=current["included_accounts"],
        excluded_accounts=excluded,
        metrics={"growth_by_category": growth},
        caveats=[
            *current["caveats"],
            "Comparison periods are shifted by the same length as the current period "
            "(month-over-month or year-over-year, as requested).",
        ],
        methodology=(
            "For each category, the current-period total is compared with the equivalent "
            "previous period (same length, shifted back one month or one year). Delta and "
            "percentage change are computed deterministically."
        ),
    ).as_dict()


def identify_spending_concentration(
    db: Session, household_id, *, start_date: date, end_date: date
) -> dict:
    result = spending_by_category(db, household_id, start_date=start_date, end_date=end_date)
    cats = sorted(result["metrics"]["categories"], key=lambda r: r["total"])
    total = result["metrics"]["total_spending"]
    cumulative = 0.0
    for r in cats:
        cumulative += r["total"]
        r["cumulative_share"] = money(safe_div(cumulative, total), 4) if total else None
    top3_share = money(safe_div(sum(r["total"] for r in cats[:3]), total), 4) if total else None
    return AnalyticResult(
        name="identify_spending_concentration",
        inputs={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=result["included_accounts"],
        excluded_accounts=result["excluded_accounts"],
        metrics={
            "categories": cats,
            "total_spending": result["metrics"]["total_spending"],
            "top3_share": top3_share,
        },
        caveats=result["caveats"],
        methodology=(
            "Categories are ranked by spending and cumulative shares computed; top3_share "
            "is the share of spending in the three largest categories."
        ),
    ).as_dict()


def detect_unusual_transactions(
    db: Session, household_id, *, account_id=None, start_date: date, end_date: date
) -> dict:
    """Flag expenses that are statistically unusual for their account/merchant.

    Uses mean + k*std of absolute expense amounts over the trailing 12 months.
    Deterministic and transparent; not an LLM judgment.
    """
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    trailing_start = end_date - relativedelta(months=12)
    included, excluded = scope_accounts(db, household_id)
    ids = [a.id for a in included]
    if account_id:
        ids = [i for i in ids if str(i) == str(account_id)]

    base_txns = _expense_query(db, household_id, trailing_start, end_date, ids)
    window_txns = [t for t in base_txns if t.posted_date >= start_date]

    # Baseline per (account, merchant_or_payee) group.
    groups: dict[tuple, list[float]] = {}
    for t in base_txns:
        key = (str(t.account_id), str(t.merchant_id) if t.merchant_id else (t.payee or "unknown"))
        groups.setdefault(key, []).append(abs(float(t.amount)))

    k = 2.5
    unusual = []
    for t in window_txns:
        key = (str(t.account_id), str(t.merchant_id) if t.merchant_id else (t.payee or "unknown"))
        amt = abs(float(t.amount))
        hist = groups.get(key, [])
        mean = sum(hist) / len(hist) if hist else 0.0
        std = (sum((x - mean) ** 2 for x in hist) / len(hist)) ** 0.5 if len(hist) > 1 else 0.0
        threshold = mean + k * std
        is_unusual = len(hist) >= 3 and std > 0 and amt > threshold
        reason = (
            f"Amount {amt:.2f} exceeds {k:.1f}σ above the trailing mean {mean:.2f} "
            f"(threshold {threshold:.2f}) for this account/merchant."
            if is_unusual
            else ""
        )
        if is_unusual:
            unusual.append(
                {
                    "transaction_id": str(t.id),
                    "account_id": str(t.account_id),
                    "posted_date": t.posted_date.isoformat(),
                    "amount": money(amt),  # unsigned spend
                    "payee": t.payee,
                    "merchant_id": str(t.merchant_id) if t.merchant_id else None,
                    "reason": reason,
                    "baseline_mean": money(mean),
                    "baseline_std": money(std),
                    "threshold": money(threshold),
                }
            )
    unusual.sort(key=lambda r: r["amount"])

    return AnalyticResult(
        name="detect_unusual_transactions",
        inputs={
            "account_id": str(account_id) if account_id else None,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        },
        date_range={
            "start": start_date.isoformat(),
            "end": end_date.isoformat(),
            "baseline_start": trailing_start.isoformat(),
        },
        included_accounts=[account_dict(a) for a in included if str(a.id) in [str(i) for i in ids]],
        excluded_accounts=excluded,
        metrics={"unusual_transactions": unusual, "sigma_multiple": k},
        caveats=[
            "Detection requires at least 3 historical transactions in the same "
            "account/merchant group; groups with less history are not flagged.",
            "This is a statistical screen, not a fraud judgment.",
        ],
        methodology=(
            f"Expense amounts are compared against the mean and standard deviation of "
            f"the same account/merchant group over the trailing 12 months; amounts above "
            f"mean + {k}σ are flagged."
        ),
    ).as_dict()


def calculate_essential_monthly_spend(
    db: Session, household_id, *, lookback_months: int = 6
) -> dict:
    """Average monthly spend on essential categories over complete trailing months."""
    today = today_utc()
    current_start = today.replace(day=1)
    start = (current_start - relativedelta(months=lookback_months)).replace(day=1)
    end = current_start - relativedelta(days=1)  # last day of previous month

    included, excluded = scope_accounts(db, household_id)
    txns = _expense_query(db, household_id, start, end, [a.id for a in included])
    cats = _category_names(db, household_id)

    monthly: dict[str, float] = {}
    essential_rows: dict[str, float] = {}
    for txn in txns:
        for cat_id, amt in _effective_splits(db, txn):
            if cat_id in cats and cats[cat_id]["is_essential"]:
                mk = month_key(txn.posted_date)
                # Unsigned spending.
                monthly[mk] = monthly.get(mk, 0.0) - amt
                essential_rows[cat_id] = essential_rows.get(cat_id, 0.0) - amt

    n = len(monthly) or 1
    avg = sum(monthly.values()) / n
    by_category = [
        {
            "category_id": cid,
            "category_name": cats.get(cid, {}).get("name", "?"),
            "average_monthly": money(v / n),
        }
        for cid, v in sorted(essential_rows.items(), key=lambda kv: kv[1])
    ]

    return AnalyticResult(
        name="calculate_essential_monthly_spend",
        inputs={"lookback_months": lookback_months},
        date_range={"start": start.isoformat(), "end": end.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "average_essential_monthly_spend": money(avg),
            "complete_months_observed": len(monthly),
            "by_category": by_category,
        },
        caveats=[
            f"Based on {len(monthly)} complete trailing month(s) of data; the current "
            "partial month is excluded.",
            "Essential classification comes from the category configuration (is_essential).",
        ],
        methodology=(
            "Total essential-category spending (negative amounts, unsigned) per complete "
            "calendar month, averaged over the trailing N complete months."
        ),
    ).as_dict()


def categorizer_queue(
    db: Session,
    household_id,
    *,
    start_date: date,
    end_date: date,
    category_name: str | None = None,
    limit: int = 200,
) -> dict:
    """Spending of one category (uncategorized by default) grouped by merchant.

    Feeds the categorizer wizard: one row per merchant with its total, how many
    transactions it covers, the date span, a few raw descriptions to recognise
    it by, and the category the household's own rules already resolve. The
    wizard needs to know what a merchant *is* before it can ask for a category,
    which is why the descriptions travel with the totals.
    """
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    included, excluded = scope_accounts(db, household_id)
    txns = _expense_query(db, household_id, start_date, end_date, [a.id for a in included])
    cats = _category_names(db, household_id)
    mnames = _merchant_names(db, household_id)
    bucket = (category_name or "Uncategorized").strip()
    target_ids = {cat_id for cat_id, meta in cats.items() if meta["name"] == bucket}
    if bucket != "Uncategorized" and not target_ids:
        target_ids = {"__no_such_category__"}

    splits: dict = {}
    if txns:
        split_rows = db.execute(
            select(TransactionSplit.transaction_id, TransactionSplit.category_id, TransactionSplit.amount)
            .where(TransactionSplit.transaction_id.in_([t.id for t in txns]))
        ).all()
        for txn_id, split_category, amount in split_rows:
            splits.setdefault(txn_id, []).append((str(split_category) if split_category else "uncategorized", float(amount)))

    groups: dict[str, dict] = {}
    for txn in txns:
        portions = splits.get(txn.id)
        if portions is not None:
            # A split transaction belongs here only through the slices that
            # carry this category; the rest is already filed elsewhere.
            in_bucket = [amt for cat_id, amt in portions if _in_bucket(cat_id, bucket, target_ids)]
        else:
            own = str(txn.category_id) if txn.category_id else "uncategorized"
            in_bucket = [float(txn.amount)] if _in_bucket(own, bucket, target_ids) else []
        amount = sum(in_bucket)
        if amount >= 0:
            continue
        key = (
            str(txn.merchant_id)
            if txn.merchant_id
            else f"payee:{normalize_text(txn.payee or txn.original_description or '')}"
        )
        name = (
            mnames.get(str(txn.merchant_id), "Unknown merchant")
            if txn.merchant_id
            else (txn.payee or txn.original_description or "Unknown payee")
        )
        entry = groups.setdefault(
            key,
            {
                "merchant_id": str(txn.merchant_id) if txn.merchant_id else None,
                "name": name,
                "total": 0.0,
                "transaction_count": 0,
                "first_date": txn.posted_date,
                "last_date": txn.posted_date,
                "samples": [],
            },
        )
        entry["total"] -= amount  # unsigned
        entry["transaction_count"] += 1
        entry["first_date"] = min(entry["first_date"], txn.posted_date)
        entry["last_date"] = max(entry["last_date"], txn.posted_date)
        description = (txn.payee or txn.original_description or "").strip()
        if description and description not in entry["samples"] and len(entry["samples"]) < 3:
            entry["samples"].append(description[:80])

    _suggest_categories(db, household_id, groups, cats)
    rows = sorted(groups.values(), key=lambda r: r["total"], reverse=True)
    grand_total = sum(row["total"] for row in rows)
    grand_count = sum(row["transaction_count"] for row in rows)
    for row in rows:
        row["total"] = money(row["total"])

    limited = rows[:limit]
    return AnalyticResult(
        name="categorizer_queue",
        inputs={
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "category_name": bucket,
            "limit": limit,
        },
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "category_name": bucket,
            "total": money(grand_total),
            "transaction_count": grand_count,
            "merchant_count": len(rows),
            "groups": limited,
            "truncated": len(rows) > limit,
        },
        caveats=[*_period_caveats(start_date, end_date, len(txns))],
        methodology=(
            "Expense transactions filed under one category (uncategorized by default) "
            "are grouped by merchant. Split transactions contribute only their slices "
            "in that category. Totals are unsigned and largest first; the suggested "
            "category is what the household's existing merchant defaults and rules "
            "already resolve, never a guess."
        ),
    ).as_dict()


def _in_bucket(category_key: str, bucket: str, target_ids: set) -> bool:
    """Does one slice of a transaction belong to the queue's category?"""
    if bucket == "Uncategorized":
        return category_key in ("uncategorized", "None")
    return category_key in target_ids


def _suggest_categories(
    db: Session, household_id, groups: dict[str, dict], cats: dict[str, dict]
) -> None:
    """Attach what the household's own defaults and rules already resolve."""
    from app.services.rules import active_rules, rule_matches

    merchant_defaults = {
        str(merchant_id): str(category_id)
        for merchant_id, category_id in db.execute(
            select(Merchant.id, Merchant.default_category_id).where(
                Merchant.household_id == household_id,
                Merchant.default_category_id.isnot(None),
            )
        ).all()
    }
    rules = active_rules(db, household_id)
    for group in groups.values():
        merchant_id = group["merchant_id"]
        payee = group["name"]
        description = group["samples"][0] if group["samples"] else None
        category_id = merchant_defaults.get(merchant_id or "")
        source = "merchant" if category_id else None
        if category_id is None:
            for rule in rules:
                if rule_matches(rule, payee, description):
                    category_id = str(rule.category_id)
                    source = "rule"
                    break
        meta = cats.get(category_id or "", {})
        group["suggested_category_id"] = category_id
        group["suggested_category_name"] = meta.get("name")
        group["suggested_source"] = source
