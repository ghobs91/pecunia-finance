"""Data-quality reporting across accounts, snapshots, and transactions."""


from dateutil.relativedelta import relativedelta
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.base import (
    AnalyticResult,
    account_dict,
    scope_accounts,
    today_utc,
)
from app.models.accounts import AccountBalanceSnapshot
from app.models.imports import ImportBatch
from app.models.transactions import Transaction
from app.services.card_payments import (
    card_coverage_note,
    format_amount,
    uncovered_card_payments,
)


def generate_data_quality_report(db: Session, household_id) -> dict:
    today = today_utc()
    twelve_ago = today - relativedelta(months=12)
    included, excluded = scope_accounts(db, household_id, include_excluded=True)

    last_txn = dict(db.execute(
        select(Transaction.account_id, func.max(Transaction.posted_date))
        .where(Transaction.household_id == household_id)
        .group_by(Transaction.account_id)
    ).all())
    # Investment transactions count as account activity too.
    from app.models.investments import InvestmentTransaction

    inv_txn = dict(db.execute(
        select(InvestmentTransaction.account_id, func.max(InvestmentTransaction.trade_date))
        .where(InvestmentTransaction.household_id == household_id)
        .group_by(InvestmentTransaction.account_id)
    ).all())
    for account_id, trade_date in inv_txn.items():
        current = last_txn.get(account_id)
        if current is None or trade_date > current:
            last_txn[account_id] = trade_date
    last_snap = dict(db.execute(
        select(AccountBalanceSnapshot.account_id, func.max(AccountBalanceSnapshot.as_of_date))
        .where(AccountBalanceSnapshot.account_id.in_([a.id for a in included]))
        .group_by(AccountBalanceSnapshot.account_id)
    ).all())

    latest_batch = db.scalar(
        select(func.max(ImportBatch.created_at)).where(ImportBatch.household_id == household_id)
    )

    per_account = []
    for a in included:
        lt = last_txn.get(a.id)
        ls = last_snap.get(a.id)
        txn_age = (today - lt).days if lt else None
        snap_age = (today - ls).days if ls else None
        # High-frequency accounts get a short freshness window; savings-type
        # accounts legitimately see activity only once a month.
        if a.type in {"checking", "credit_card"}:
            threshold = 14
        elif a.type in {"savings", "money_market", "certificate_of_deposit"}:
            threshold = 45
        else:
            threshold = 60
        stale = (txn_age is None and snap_age is None) or (
            (txn_age if txn_age is not None else 10**9) > threshold
            and (snap_age if snap_age is not None else 10**9) > threshold
        )
        if txn_age is None and snap_age is None:
            level = "missing"
        elif stale:
            level = "stale"
        elif (txn_age is not None and txn_age > 3) or (snap_age is not None and snap_age > 3):
            level = "partial"
        else:
            level = "good"
        per_account.append(
            {
                **account_dict(a),
                "last_transaction_date": lt.isoformat() if lt else None,
                "last_snapshot_date": ls.isoformat() if ls else None,
                "days_since_last_activity": txn_age,
                "days_since_last_snapshot": snap_age,
                "quality_level": level,
            }
        )

    # Monthly coverage of spending data for the trailing 12 months.
    month_rows = db.execute(
        select(Transaction.posted_date)
        .where(
            Transaction.household_id == household_id,
            Transaction.posted_date >= twelve_ago,
            Transaction.amount < 0,
            Transaction.is_transfer.is_(False),
        )
    ).scalars().all()
    monthly_counts = {}
    for d in month_rows:
        key = d.strftime("%Y-%m")
        monthly_counts[key] = monthly_counts.get(key, 0) + 1
    months_total = 12
    months_with_data = len([k for k in monthly_counts if k >= twelve_ago.strftime("%Y-%m")])

    level_order = {"missing": 0, "stale": 1, "partial": 2, "good": 3}
    overall = min((level_order[a["quality_level"]] for a in per_account), default=0)
    overall_level = {v: k for k, v in level_order.items()}[overall]

    issues = [
        f"{a['name']}: {a['quality_level']} — last activity {a['last_transaction_date'] or 'never'}"
        for a in per_account if a["quality_level"] in {"missing", "stale"}
    ]
    if months_with_data < months_total:
        issues.append(
            f"Spending data covers {months_with_data} of the last {months_total} months."
        )

    # Card payments never count as spending, so a card whose purchases are not
    # imported leaves spending smaller than it really was. That is only visible
    # by comparing payments against card activity, so it belongs here.
    uncovered = uncovered_card_payments(db, household_id=household_id, start=twelve_ago, end=today)
    if uncovered["total"] > 0.005:
        issues.append(
            f"{format_amount(uncovered['total'])} of card payments has no purchases recorded: "
            f"{card_coverage_note(uncovered)}. Spending excludes them, so import or link those "
            "cards to see what was bought."
        )

    return AnalyticResult(
        name="generate_data_quality_report",
        inputs={},
        date_range={"start": twelve_ago.isoformat(), "end": today.isoformat()},
        included_accounts=per_account,
        excluded_accounts=[],
        metrics={
            "overall_quality": overall_level,
            "account_count": len(per_account),
            "months_with_spending_data": months_with_data,
            "months_in_window": months_total,
            "latest_import_at": latest_batch.isoformat() if latest_batch else None,
            "uncovered_card_payments": uncovered,
            "issues": issues,
        },
        caveats=[
            "Quality levels are heuristic thresholds (activity within ~2 weeks for "
            "transactional accounts, ~6 weeks for investment accounts).",
            "A 'partial' level means data exists but is older than the freshness window.",
            "Card payments are excluded from spending; payments whose card has no imported "
            "purchases are listed as uncovered, and that spending is not counted anywhere.",
        ],
        methodology=(
            "Per-account quality is derived from the age of the latest transaction and "
            "balance snapshot: good (<= 3 days), partial (> 3 days), stale (beyond the "
            "account-type threshold), missing (no data at all). Monthly coverage counts "
            "distinct months with non-transfer expense transactions."
        ),
    ).as_dict()
