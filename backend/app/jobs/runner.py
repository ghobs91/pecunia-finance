"""Job runner interface.

Isolated behind `JobRunner` so APScheduler can be replaced with
Celery/Redis later without touching job logic or call sites. Job
functions live in tasks.py and depend only on a DB session factory.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.logging_conf import get_logger

log = get_logger("pecunia.jobs")


class JobRunner(ABC):
    """Schedules and executes background jobs."""

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def shutdown(self) -> None: ...


class NullJobRunner(JobRunner):
    """No-op runner used when jobs are disabled or in tests."""

    def start(self) -> None:
        log.info("jobs_disabled")

    def shutdown(self) -> None:
        pass
