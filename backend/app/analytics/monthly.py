"""Monthly category spending series (for stacked trend charts)."""

from datetime import date

from dateutil.relativedelta import relativedelta
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    money,
    month_key,
    scope_accounts,
)
from app.analytics.spending import _category_names, _effective_splits, _expense_query


def spending_monthly_by_category(db: Session, household_id, *, start_date: date, end_date: date) -> dict:
    """Per-calendar-month category totals (unsigned) over [start, end]."""
    if start_date > end_date:
        start_date, end_date = end_date, start_date
    included, excluded = scope_accounts(db, household_id)
    txns = _expense_query(db, household_id, start_date, end_date, [a.id for a in included])
    cats = _category_names(db, household_id)

    monthly: dict[str, dict[str, float]] = {}
    for txn in txns:
        mk = month_key(txn.posted_date)
        bucket = monthly.setdefault(mk, {})
        for cat_id, amt in _effective_splits(db, txn):
            bucket[cat_id] = bucket.get(cat_id, 0.0) - amt  # unsigned

    # Category ordering by grand total (top 8 + "other").
    grand: dict[str, float] = {}
    for bucket in monthly.values():
        for cat_id, total in bucket.items():
            grand[cat_id] = grand.get(cat_id, 0.0) + total
    top = [cid for cid, _ in sorted(grand.items(), key=lambda kv: kv[1], reverse=True)[:8]]
    top_names = {cid: cats.get(cid, {}).get("name", "Uncategorized") for cid in top}

    series = []
    cur = start_date.replace(day=1)
    today = date.today()
    while cur <= end_date:
        mk = month_key(cur)
        bucket = monthly.get(mk, {})
        point: dict = {"month": mk, "is_partial": mk == month_key(today)}
        for cid in top:
            point[f"cat:{cid}"] = money(bucket.get(cid, 0.0))
        point["other"] = money(sum(v for k, v in bucket.items() if k not in top))
        point["total"] = money(sum(bucket.values()))
        series.append(point)
        cur = (cur + relativedelta(months=1)).replace(day=1)

    return AnalyticResult(
        name="spending_monthly_by_category",
        inputs={"start_date": start_date.isoformat(), "end_date": end_date.isoformat()},
        date_range={"start": start_date.isoformat(), "end": end_date.isoformat()},
        included_accounts=[account_dict(a) for a in included],
        excluded_accounts=excluded,
        metrics={
            "categories": [{"id": cid, "name": name} for cid, name in top_names.items()],
            "series": series,
        },
        caveats=[
            "Top 8 categories by total are shown individually; the rest are aggregated as 'other'.",
            "The current month is flagged as partial and not comparable to complete months.",
        ],
        methodology=(
            "Non-transfer expense transactions are aggregated per calendar month and "
            "category (splits respected). Totals are unsigned. Only the 8 largest "
            "categories over the whole range are broken out."
        ),
    ).as_dict()
