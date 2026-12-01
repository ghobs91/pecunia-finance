"""Background job implementations (pure functions over a DB session)."""

from __future__ import annotations

from datetime import UTC, datetime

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
    from app.services.recurring import next_expected_date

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
            rule.next_expected_date = next_expected_date(
                latest.posted_date, rule.frequency, rule.day_of_month
            )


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


def daily_balance_snapshot_job() -> None:
    """Nightly: record today's balance for every active account.

    Without this, net-worth history only moved when a connector synced or
    someone posted a snapshot by hand.
    """
    from app.services.snapshots import snapshot_today

    db: Session = SessionLocal()
    try:
        summary = snapshot_today(db)
        log.info("snapshot_job_complete", **summary)
    except Exception:
        db.rollback()
        log.exception("snapshot_job_failed")
    finally:
        db.close()


def daily_alerts_job() -> None:
    """Morning: compute the alert digest for every household and log it.

    Delivery is intentionally local — Pecunia has no outbound mail; the job exists so the
    digest is materialised and visible in the logs every day, and the same rows feed the
    "Needs attention" card in the app.
    """
    from app.analytics.alerts import generate_alerts
    from app.models.entities import Household

    db: Session = SessionLocal()
    try:
        households = db.scalars(select(Household)).all()
        for household in households:
            try:
                metrics = generate_alerts(db, household.id)["metrics"]
                log.info(
                    "alert_digest",
                    household=str(household.id),
                    total=metrics["total"],
                    high=metrics["counts"]["high"],
                    medium=metrics["counts"]["medium"],
                    low=metrics["counts"]["low"],
                    top=[a["title"] for a in metrics["alerts"][:3]],
                )
            except Exception:
                db.rollback()
                log.exception("alert_digest_failed", household=str(household.id))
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
        institutions = db.scalars(
            select(Institution).where(
                Institution.is_active.is_(True),
                Institution.parent_institution_id.is_(None),
            )
        ).all()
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


def recognize_transactions_job() -> None:
    """Daily: re-run income and transfer recognition across every household.

    The import path recognises each batch, but rows imported before a rule
    existed, or whose counter-leg arrived later, need a periodic sweep. The
    sweep is the same code as the import path, so it cannot disagree with it.
    """
    from app.services.recognition import recognize_household

    db: Session = SessionLocal()
    try:
        households = db.scalars(select(Household)).all()
        for hh in households:
            try:
                summary = recognize_household(db, household_id=hh.id)
                log.info("recognition_job", household=str(hh.id), **summary)
                db.commit()
            except Exception:
                db.rollback()
                log.exception("recognition_failed", household=str(hh.id))
    finally:
        db.close()


def refresh_property_values_job() -> None:
    """Daily: re-price every property for households with usable Bridge credentials.

    Households without a Server Token are skipped silently; a per-household
    failure is logged and does not stop the others.
    """
    from app.services.properties import refresh_household_properties

    db: Session = SessionLocal()
    try:
        households = db.scalars(select(Household)).all()
        for hh in households:
            try:
                result = refresh_household_properties(db, hh.id)
                if result.get("refreshed") or result.get("failed"):
                    log.info("property_refresh", household=str(hh.id), **result)
            except Exception:
                db.rollback()
                log.exception("property_refresh_failed", household=str(hh.id))
    finally:
        db.close()
