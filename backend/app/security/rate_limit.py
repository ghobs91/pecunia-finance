"""In-memory sliding-window rate limiter for login attempts.

Per (IP, username) and per (IP) buckets. In-memory is fine for a
single-instance home server; swap for Redis-backed storage if Celery
and multiple workers are introduced.
"""

import threading
import time
from collections import defaultdict, deque

from app.config import settings


class LoginRateLimiter:
    def __init__(self, max_attempts: int, window_seconds: int):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def is_blocked(self, ip: str, username: str | None = None) -> bool:
        now = time.monotonic()
        with self._lock:
            if username:
                self._prune(self._buckets[f"user:{username}"], now)
                if len(self._buckets[f"user:{username}"]) >= self.max_attempts:
                    return True
            self._prune(self._buckets[f"ip:{ip}"], now)
            return len(self._buckets[f"ip:{ip}"]) >= self.max_attempts * 3

    def record_failure(self, ip: str, username: str | None = None) -> None:
        now = time.monotonic()
        with self._lock:
            self._buckets[f"ip:{ip}"].append(now)
            if username:
                self._buckets[f"user:{username}"].append(now)
            self._prune(self._buckets[f"ip:{ip}"], now)

    def record_success(self, ip: str, username: str | None = None) -> None:
        with self._lock:
            self._buckets.pop(f"ip:{ip}", None)
            if username:
                self._buckets.pop(f"user:{username}", None)


login_rate_limiter = LoginRateLimiter(
    max_attempts=settings.login_max_attempts, window_seconds=settings.login_window_seconds
)
