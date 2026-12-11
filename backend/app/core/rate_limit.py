"""
Small in-memory sliding-window rate limiter and client-IP helper.

Limits are per process and reset when the process restarts. That is adequate for
a single-worker deployment (the Render free tier); with several workers or
instances use a shared store (Redis) instead. Standard library only.
"""
import ipaddress
import threading
import time
from collections import deque
from typing import Callable, Deque, Dict, Optional


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        super().__init__("rate limit exceeded")
        self.retry_after = max(1, int(retry_after))


def extract_client_ip(xff_header: Optional[str], peer_host: Optional[str], trusted_hops: int) -> str:
    """
    Return the client IP.

    trusted_hops == 0: use the TCP peer (correct when the app is exposed directly).
    trusted_hops == N > 0: the app sits behind N trusted proxies, each of which
    appends the address it received the connection from to X-Forwarded-For. The
    N-th entry from the RIGHT is therefore the real client; everything to its
    left may have been written by the client and is ignored.
    """
    peer = peer_host or "unknown"
    if trusted_hops > 0 and xff_header:
        parts = [p.strip() for p in xff_header.split(",") if p.strip()]
        if len(parts) >= trusted_hops:
            candidate = parts[-trusted_hops]
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    return peer


def sanitize_forwarded_for(value: Optional[str], max_length: int = 200) -> str:
    """
    X-Forwarded-For rendered for the security log, so the number of proxies in front of the app can be read off a
    single line. The header is client-influenced, so only characters that can appear in IP lists are kept
    (no quotes, newlines or control characters: it cannot forge log lines) and the length is capped.
    """
    if not value:
        return "-"
    cleaned = "".join(ch for ch in value if ch in "0123456789abcdefABCDEF:., ")
    cleaned = " ".join(cleaned.split())
    return (cleaned[:max_length] + "...") if len(cleaned) > max_length else (cleaned or "-")


def limiter_key_for_ip(ip: str) -> str:
    """
    Identity used for per-IP limits. A single IPv6 connection normally controls a whole /64 network (about
    1.8e19 addresses), so keying on the exact address would let one client rotate addresses and reset every limit.
    IPv6 clients are therefore keyed by their /64 prefix; IPv4-mapped IPv6 addresses count as the IPv4 address.
    (Logs still record the exact address.)
    """
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: int,
        max_keys: int = 50_000,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._clock = clock
        self._events: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, dq: Deque[float], now: float) -> None:
        cutoff = now - self.window
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def _gc(self, now: float) -> None:
        if len(self._events) <= self.max_keys:
            return
        for k in list(self._events):
            dq = self._events[k]
            self._prune(dq, now)
            if not dq:
                del self._events[k]
        if len(self._events) > self.max_keys:
            # Still too many live keys: drop the oldest tenth.
            by_age = sorted(self._events, key=lambda k: self._events[k][-1])
            for k in by_age[: max(1, len(by_age) // 10)]:
                del self._events[k]

    def _retry_after_locked(self, dq: Deque[float], now: float) -> int:
        if not dq:
            return 1
        return int(dq[0] + self.window - now) + 1

    def check(self, key: str) -> None:
        """Raise RateLimitExceeded if the key is already at its limit (does not record)."""
        now = self._clock()
        with self._lock:
            dq = self._events.get(key)
            if not dq:
                return
            self._prune(dq, now)
            if not dq:
                del self._events[key]
                return
            if len(dq) >= self.limit:
                raise RateLimitExceeded(self._retry_after_locked(dq, now))

    def hit(self, key: str) -> None:
        now = self._clock()
        with self._lock:
            self._gc(now)
            dq = self._events.setdefault(key, deque())
            self._prune(dq, now)
            dq.append(now)

    def check_and_hit(self, key: str) -> None:
        """Count one request; raise if it exceeds the limit."""
        now = self._clock()
        with self._lock:
            self._gc(now)
            dq = self._events.setdefault(key, deque())
            self._prune(dq, now)
            if len(dq) >= self.limit:
                raise RateLimitExceeded(self._retry_after_locked(dq, now))
            dq.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


# --- Shared limiter instances (tuned for a school-sized deployment) ---------------
# Request-rate limits (every request counts).
LOGIN_REQUESTS_PER_IP = SlidingWindowLimiter(limit=60, window_seconds=60)
REGISTER_REQUESTS_PER_IP = SlidingWindowLimiter(limit=20, window_seconds=3600)
REFRESH_REQUESTS_PER_IP = SlidingWindowLimiter(limit=120, window_seconds=60)
# Failure counters (only failed attempts count; success resets the pair key).
LOGIN_FAILS_PER_PAIR = SlidingWindowLimiter(limit=5, window_seconds=900)      # ip|username
LOGIN_FAILS_PER_IP = SlidingWindowLimiter(limit=100, window_seconds=900)
REGISTER_FAILS_PER_PAIR = SlidingWindowLimiter(limit=5, window_seconds=3600)  # ip|admission_number
REGISTER_FAILS_PER_IP = SlidingWindowLimiter(limit=15, window_seconds=3600)
PASSWORD_FAILS_PER_USER = SlidingWindowLimiter(limit=5, window_seconds=900)

# Per-user budgets for signed-in users on the endpoints that cost real resources (memory, CPU, database
# space) or that create content other people will see. Generous for normal use; they stop scripts and mistakes.
UPLOADS_PER_USER = SlidingWindowLimiter(limit=30, window_seconds=3600)          # assignment files, datesheets
CSV_IMPORTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=3600)      # marks CSV import
EXPORTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=600)           # PDF / Excel reports
SIMULATOR_PER_USER = SlidingWindowLimiter(limit=120, window_seconds=60)         # what-if predictions (slider drags)
DOUBTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=3600)           # new student doubts
ANNOUNCEMENTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=3600)    # new notices

ALL_LIMITERS = (
    LOGIN_REQUESTS_PER_IP, REGISTER_REQUESTS_PER_IP, REFRESH_REQUESTS_PER_IP,
    LOGIN_FAILS_PER_PAIR, LOGIN_FAILS_PER_IP,
    REGISTER_FAILS_PER_PAIR, REGISTER_FAILS_PER_IP, PASSWORD_FAILS_PER_USER,
    UPLOADS_PER_USER, CSV_IMPORTS_PER_USER, EXPORTS_PER_USER, SIMULATOR_PER_USER,
    DOUBTS_PER_USER, ANNOUNCEMENTS_PER_USER,
)


def reset_all_limiters() -> None:
    """Test helper."""
    for lim in ALL_LIMITERS:
        lim.clear()
