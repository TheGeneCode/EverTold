"""An in-process fixed-window rate limiter for login and claim, sync and search.

Each bucket remembers its own window, so a burst of short-window buckets never sweeps
away long-window ones (login buckets last an hour, sync buckets a minute).

Evertold is a single container serving one family, so a `slowapi`/Redis-shaped abstraction
would buy nothing. Counters live in a module-level dict guarded by a lock and reset when
the process restarts — accepted and documented, not an oversight.

Which address a request is bucketed under depends on `EVERTOLD_TRUSTED_PROXY`; see
`client_ip` and docs/ops/HARDENING.md § The `EVERTOLD_TRUSTED_PROXY` contract.
"""

import ipaddress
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
    window: timedelta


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
            return self._hit(bucket, limit, moment).attempts <= limit.max_attempts

    def blocked(self, bucket: str, limit: RateLimit, *, now: datetime | None = None) -> bool:
        """True when `bucket` has spent its budget in the current window. Records nothing."""
        moment = now if now is not None else utcnow()
        with self._lock:
            held = self._buckets.get(bucket)
            if held is None or moment - held.started_at >= limit.window:
                return False
            return held.attempts >= limit.max_attempts

    def record(self, bucket: str, limit: RateLimit, *, now: datetime | None = None) -> None:
        """Count one attempt (a failure, for failure-only buckets) without deciding anything."""
        moment = now if now is not None else utcnow()
        with self._lock:
            self._hit(bucket, limit, moment)

    def _hit(self, bucket: str, limit: RateLimit, moment: datetime) -> _Bucket:
        """Start or increment `bucket`. Caller must hold the lock."""
        existing = self._buckets.get(bucket)
        if existing is None or moment - existing.started_at >= limit.window:
            if len(self._buckets) >= _PRUNE_THRESHOLD:
                self._prune(moment)
            existing = _Bucket(started_at=moment, attempts=1, window=limit.window)
            self._buckets[bucket] = existing
            return existing
        existing.attempts += 1
        return existing

    def _prune(self, now: datetime) -> None:
        """Drop buckets whose own window has elapsed. Caller must hold the lock."""
        expired = [
            key for key, held in self._buckets.items() if now - held.started_at >= held.window
        ]
        for key in expired:
            del self._buckets[key]

    def reset(self) -> None:
        """Clear every bucket. Test-only — conftest calls it between tests."""
        with self._lock:
            self._buckets.clear()


limiter = RateLimiter()


#: Set by the Cloudflare edge on every request it forwards, and not forgeable by a caller
#: when the tunnel is the only ingress: cloudflared originates the connection outbound, so
#: nothing can reach this app without passing through the edge that rewrites this header.
_CF_CLIENT_IP_HEADER = "cf-connecting-ip"
_FORWARDED_FOR_HEADER = "x-forwarded-for"


def _valid_address(value: str) -> str | None:
    """`value` stripped, if it parses as an IP address; otherwise None."""
    candidate = value.strip()
    try:
        ipaddress.ip_address(candidate)
    except ValueError:
        return None
    return candidate


def client_ip(request: Request) -> str:
    """The caller's address, believing a proxy header only in the mode configured for it.

    Behind a proxy `request.client.host` is the proxy's address for *every* visitor, which
    would collapse every per-client rate limit into one shared bucket. Behind no proxy, a
    believed header is a free rate-limit bypass. `EVERTOLD_TRUSTED_PROXY` picks one:

    - `off` (default): headers are ignored; the direct peer is the client.
    - `cloudflare`: only `CF-Connecting-IP`, which the edge rewrites on every request. A
      missing or empty value uses the direct peer; `X-Forwarded-For` is never read.
    - `forwarded`: `X-Forwarded-For` read from the **right**, `EVERTOLD_TRUSTED_PROXY_HOPS`
      entries in (1 = the entry the nearest proxy appended). Fewer entries than hops means
      the request did not pass through all your proxies, so the direct peer is used.

    Invariants: there is no leftmost-hop fallback anywhere (the leftmost entry is whatever
    the caller sent). A claimed value that does not parse as an IP address (garbage,
    `host:port`, empty) uses the direct peer, which bounds bucket-key cardinality to real
    addresses. Every failure resolves to `direct or "unknown"` — throttleable, not forgeable.
    """
    from evertold.config import ProxyTrust, get_settings

    settings = get_settings()
    direct = request.client.host if request.client is not None else ""
    fallback = direct or _UNKNOWN_CLIENT
    mode = settings.trusted_proxy
    if mode is ProxyTrust.off:
        return fallback
    if mode is ProxyTrust.cloudflare:
        claimed = request.headers.get(_CF_CLIENT_IP_HEADER, "")
    else:  # forwarded
        hops = [part.strip() for part in request.headers.get(_FORWARDED_FOR_HEADER, "").split(",")]
        hops = [hop for hop in hops if hop]
        n = settings.trusted_proxy_hops
        claimed = hops[-n] if len(hops) >= n else ""
    return _valid_address(claimed) or fallback


def _bucket_address(address: str) -> str:
    """Collapse an IPv6 address to its /64 so one network cannot mint unlimited buckets.

    IPv4-mapped IPv6 unwraps to the IPv4 form; IPv4 and non-addresses (`unknown`) pass through.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{ip}/64", strict=False).network_address) + "/64"
    return address


def client_bucket(request: Request, prefix: str) -> str:
    """A per-client bucket key. See `client_ip` for how the address is resolved."""
    return f"{prefix}:{_bucket_address(client_ip(request))}"


def session_bucket(request: Request, prefix: str, *, session_id: str | None) -> str:
    """A per-device-session bucket, falling back to the client address.

    Used for authenticated, high-frequency routes (sync, search): a family sharing one home
    address would otherwise share one bucket and throttle itself, while a device that has
    genuinely gone haywire would be indistinguishable from its siblings. The address
    fallback exists so an unauthenticated caller can never escape the limit merely by
    omitting a session.
    """
    if session_id:
        return f"{prefix}:session:{session_id}"
    return f"{prefix}:addr:{_bucket_address(client_ip(request))}"
