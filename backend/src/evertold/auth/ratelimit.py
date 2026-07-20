"""An in-process fixed-window rate limiter for the login and claim paths.

Evertold is a single container serving one family, so a `slowapi`/Redis-shaped abstraction
would buy nothing. Counters live in a module-level dict guarded by a lock and reset when
the process restarts — accepted and documented, not an oversight.
"""

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request

from evertold.models.base import utcnow

# Above this many live buckets, expired ones are swept before inserting a new one, so a
# hostile client cycling addresses cannot grow the dict without bound.
_PRUNE_THRESHOLD = 10_000

_UNKNOWN_CLIENT = "unknown"


@dataclass(frozen=True)
class RateLimit:
    max_attempts: int
    window: timedelta


@dataclass
class _Bucket:
    started_at: datetime
    attempts: int


class RateLimiter:
    def __init__(self) -> None:
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()

    def check(self, bucket: str, limit: RateLimit, *, now: datetime | None = None) -> bool:
        """Record an attempt and return False when the bucket is over its limit.

        Fixed window: the first attempt in a bucket starts the window; once the window has
        elapsed the count resets. Injecting `now` is what makes this testable without sleeps.
        """
        moment = now if now is not None else utcnow()
        with self._lock:
            existing = self._buckets.get(bucket)
            if existing is None or moment - existing.started_at >= limit.window:
                if len(self._buckets) >= _PRUNE_THRESHOLD:
                    self._prune(moment, limit.window)
                self._buckets[bucket] = _Bucket(started_at=moment, attempts=1)
                return True

            existing.attempts += 1
            return existing.attempts <= limit.max_attempts

    def _prune(self, now: datetime, window: timedelta) -> None:
        """Drop buckets whose window has elapsed. Caller must hold the lock."""
        expired = [key for key, held in self._buckets.items() if now - held.started_at >= window]
        for key in expired:
            del self._buckets[key]

    def reset(self) -> None:
        """Clear every bucket. Test-only — conftest calls it between tests."""
        with self._lock:
            self._buckets.clear()


limiter = RateLimiter()


def client_bucket(request: Request, prefix: str) -> str:
    """A per-client bucket key.

    `request.client` is None under some ASGI transports, so those requests share one
    bucket rather than escaping the limit entirely.
    """
    host = request.client.host if request.client is not None else _UNKNOWN_CLIENT
    return f"{prefix}:{host or _UNKNOWN_CLIENT}"
