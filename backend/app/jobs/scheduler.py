"""APScheduler-backed job runner (the MVP implementation)."""

from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import settings
from app.jobs.runner import JobRunner
from app.jobs.tasks import (
    data_freshness_check_job,
    refresh_recurring_rules_job,
    sync_connectors_job,
)
from app.logging_conf import get_logger

log = get_logger("pecunia.jobs.scheduler")


class ApschedulerJobRunner(JobRunner):
    def __init__(self) -> None:
        self._scheduler = BackgroundScheduler(timezone=settings.tz)

    def start(self) -> None:
        self._scheduler.add_job(
            refresh_recurring_rules_job,
            CronTrigger(hour=3, minute=30),
            id="recurring_refresh",
            replace_existing=True,
        )
        self._scheduler.add_job(
            data_freshness_check_job,
            CronTrigger(hour=4, minute=0),
            id="freshness_check",
            replace_existing=True,
        )
        self._scheduler.add_job(
            sync_connectors_job,
            CronTrigger(minute=15),
            id="connector_sync",
            replace_existing=True,
        )
        self._scheduler.start()
        log.info("scheduler_started", jobs=3)

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)
        log.info("scheduler_stopped")


def build_job_runner() -> JobRunner:
    if settings.jobs_enabled:
        return ApschedulerJobRunner()
    from app.jobs.runner import NullJobRunner

    return NullJobRunner()
