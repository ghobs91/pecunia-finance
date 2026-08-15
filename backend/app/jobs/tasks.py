"""Background job implementations (pure functions over a DB session)."""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.recurring import detect_recurring_expenses
from app.database import SessionLocal
from app.logging_conf import get_logger
from app.models.entities import Household
from app.models.transactions import RecurringTransactionRule, Transaction

log = get_logger("pecunia.jobs.tasks")


def refresh_recurring_rules_job() -> None:
    """Daily: refresh last/next expected dates for active recurring rules and
    surface new candidates in the log."""
    db: Session = SessionLocal()
    try:
        households = db.scalars(select(Household)).all()
        for hh in households:
            refresh_rules_for_household(db, hh.id)
            result = detect_recurring_expenses(db, hh.id)
            candidates = result["metrics"]["candidate_count"]
            log.info("recurring_scan", household=str(hh.id), candidates=candidates)
        db.commit()
    except Exception:
        db.rollback()
        log.exception("recurring_job_failed")
    finally:
        db.close()


def refresh_rules_for_household(db: Session, household_id) -> None:
    rules = db.scalars(
        select(RecurringTransactionRule).where(
            RecurringTransactionRule.household_id == household_id,
            RecurringTransactionRule.is_active.is_(True),
        )
    ).all()
    if not rules:
        return
    for rule in rules:
        latest = db.scalar(
            select(Transaction)
            .where(
                Transaction.household_id == household_id,
                Transaction.recurring_rule_id == rule.id,
            )
            .order_by(Transaction.posted_date.desc())
            .limit(1)
        )
        if latest:
            rule.last_matched_date = latest.posted_date
            rule.next_expected_date = _next_expected(latest.posted_date, rule.frequency, rule.day_of_month)


def _next_expected(last: date, frequency: str, day_of_month: int | None) -> date | None:
    from dateutil.relativedelta import relativedelta

    if frequency == "weekly":
        return last + relativedelta(weeks=1)
    if frequency == "biweekly":
        return last + relativedelta(weeks=2)
    if frequency == "monthly":
        nxt = last + relativedelta(months=1)
        if day_of_month:
            import calendar
            nxt = nxt.replace(day=min(day_of_month, calendar.monthrange(nxt.year, nxt.month)[1]))
        return nxt
    if frequency == "quarterly":
        return last + relativedelta(months=3)
    if frequency == "annually":
        return last + relativedelta(years=1)
    return None


def data_freshness_check_job() -> None:
    """Daily: log per-household staleness for observability."""
    db: Session = SessionLocal()
    try:
        households = db.scalars(select(Household)).all()
        today = datetime.now(UTC).date()
        for hh in households:
            latest = db.scalar(
                select(Transaction.posted_date)
                .where(Transaction.household_id == hh.id)
                .order_by(Transaction.posted_date.desc())
                .limit(1)
            )
            days = (today - latest).days if latest else None
            log.info("data_freshness", household=str(hh.id), days_since_latest_transaction=days)
    finally:
        db.close()


def sync_connectors_job() -> None:
    """Hourly: sync every institution that has a registered connector.

    Skips institutions whose connector_type is not in the provider registry
    (csv/seed) and logs per-institution summaries. Failures are isolated so
    one bad institution cannot block the others.
    """
    from app.imports.providers import get_provider
    from app.models.accounts import Institution
    from app.models.entities import User
    from app.services.sync import sync_institution

    db: Session = SessionLocal()
    try:
        institutions = db.scalars(select(Institution).where(Institution.is_active.is_(True))).all()
        for inst in institutions:
            if get_provider(inst.connector_type) is None:
                continue
            user = db.scalar(select(User).where(User.household_id == inst.household_id).limit(1))
            if user is None:
                continue
            try:
                summary = sync_institution(
                    db, household_id=inst.household_id, user=user, institution=inst
                )
                log.info(
                    "connector_job_synced",
                    institution=str(inst.id),
                    connector=inst.connector_type,
                    imported=summary["transactions_imported"],
                    duplicates=summary["transactions_duplicate"],
                )
            except Exception as exc:
                db.rollback()
                log.warning(
                    "connector_job_failed",
                    institution=str(inst.id),
                    connector=inst.connector_type,
                    error=str(exc),
                )
    finally:
        db.close()
