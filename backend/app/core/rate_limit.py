"""
Sliding-window rate limiter and client-IP helper with pluggable storage backends.

Supports:
- InMemoryRateLimitStore (default for single-worker local development and tests)
- DatabaseRateLimitStore (atomic SQL sliding-window store shared across workers/restarts)
- RedisRateLimitStore (atomic Lua sliding-window store for Redis-backed multi-instance deployments)
"""
import hashlib
import ipaddress
import threading
import time
import uuid
from collections import deque
from typing import Any, Callable, Deque, Dict, Optional
from sqlalchemy import text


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


class DatabaseRateLimitStore:
    """
    Shared atomic sliding-window store backed by a SQL database (PostgreSQL or SQLite).
    Multiple worker processes/instances sharing the same DB enforce consistent limits
    and survive process restarts.
    """

    def __init__(self, engine, clock: Callable[[], float] = time.time):
        self._engine = engine
        self._clock = clock
        self._dialect = engine.dialect.name
        self._lock = threading.Lock()
        self._ensure_table()

    def _ensure_table(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS rate_limit_events ("
                    "namespace VARCHAR(64) NOT NULL, "
                    "bucket_key VARCHAR(255) NOT NULL, "
                    "ts DOUBLE PRECISION NOT NULL"
                    ")"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_rate_limit_ns_key_ts "
                    "ON rate_limit_events (namespace, bucket_key, ts)"
                )
            )

    @staticmethod
    def _advisory_lock_id(namespace: str, key: str) -> int:
        digest = hashlib.sha256(f"{namespace}|{key}".encode("utf-8")).digest()
        return int.from_bytes(digest[:8], "big", signed=True)

    def _acquire_bucket_lock(self, conn, namespace: str, key: str) -> None:
        if self._dialect == "postgresql":
            conn.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"),
                {"lock_id": self._advisory_lock_id(namespace, key)},
            )

    def _begin_atomic(self):
        if self._dialect == "sqlite":
            conn = self._engine.connect()
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            return conn, True
        return self._engine.begin(), False

    def _run_atomic(self, namespace: str, key: str, fn: Callable[[Any, float], Any]):
        now = self._clock()
        if self._dialect == "sqlite":
            with self._lock:
                conn = self._engine.connect()
                try:
                    conn.exec_driver_sql("BEGIN IMMEDIATE")
                    result = fn(conn, now)
                    conn.exec_driver_sql("COMMIT")
                    return result
                except Exception:
                    try:
                        conn.exec_driver_sql("ROLLBACK")
                    except Exception:
                        pass
                    raise
                finally:
                    conn.close()
        else:
            with self._engine.begin() as conn:
                self._acquire_bucket_lock(conn, namespace, key)
                return fn(conn, now)

    def check(self, namespace: str, key: str, limit: int, window: int) -> None:
        def _op(conn, now: float):
            cutoff = now - window
            conn.execute(
                text(
                    "DELETE FROM rate_limit_events "
                    "WHERE namespace = :ns AND bucket_key = :k AND ts <= :cutoff"
                ),
                {"ns": namespace, "k": key, "cutoff": cutoff},
            )
            row = conn.execute(
                text(
                    "SELECT COUNT(*), MIN(ts) FROM rate_limit_events "
                    "WHERE namespace = :ns AND bucket_key = :k"
                ),
                {"ns": namespace, "k": key},
            ).fetchone()
            count = int(row[0] or 0)
            oldest = row[1]
            if count >= limit:
                retry_after = int((float(oldest) + window - now)) + 1 if oldest is not None else 1
                raise RateLimitExceeded(retry_after)

        self._run_atomic(namespace, key, _op)

    def hit(self, namespace: str, key: str, window: int) -> None:
        def _op(conn, now: float):
            cutoff = now - window
            conn.execute(
                text(
                    "DELETE FROM rate_limit_events "
                    "WHERE namespace = :ns AND bucket_key = :k AND ts <= :cutoff"
                ),
                {"ns": namespace, "k": key, "cutoff": cutoff},
            )
            conn.execute(
                text(
                    "INSERT INTO rate_limit_events (namespace, bucket_key, ts) "
                    "VALUES (:ns, :k, :ts)"
                ),
                {"ns": namespace, "k": key, "ts": now},
            )

        self._run_atomic(namespace, key, _op)

    def check_and_hit(self, namespace: str, key: str, limit: int, window: int) -> None:
        def _op(conn, now: float):
            cutoff = now - window
            conn.execute(
                text(
                    "DELETE FROM rate_limit_events "
                    "WHERE namespace = :ns AND bucket_key = :k AND ts <= :cutoff"
                ),
                {"ns": namespace, "k": key, "cutoff": cutoff},
            )
            row = conn.execute(
                text(
                    "SELECT COUNT(*), MIN(ts) FROM rate_limit_events "
                    "WHERE namespace = :ns AND bucket_key = :k"
                ),
                {"ns": namespace, "k": key},
            ).fetchone()
            count = int(row[0] or 0)
            oldest = row[1]
            if count >= limit:
                retry_after = int((float(oldest) + window - now)) + 1 if oldest is not None else 1
                raise RateLimitExceeded(retry_after)
            conn.execute(
                text(
                    "INSERT INTO rate_limit_events (namespace, bucket_key, ts) "
                    "VALUES (:ns, :k, :ts)"
                ),
                {"ns": namespace, "k": key, "ts": now},
            )

        self._run_atomic(namespace, key, _op)

    def reset(self, namespace: str, key: str) -> None:
        def _op(conn, _now: float):
            conn.execute(
                text("DELETE FROM rate_limit_events WHERE namespace = :ns AND bucket_key = :k"),
                {"ns": namespace, "k": key},
            )

        self._run_atomic(namespace, key, _op)

    def clear(self, namespace: str) -> None:
        with self._lock:
            with self._engine.begin() as conn:
                conn.execute(
                    text("DELETE FROM rate_limit_events WHERE namespace = :ns"),
                    {"ns": namespace},
                )


class RedisRateLimitStore:
    """
    Atomic Redis sliding-window store using Lua scripts (`ZREMRANGEBYSCORE` + `ZCARD` + `ZADD`).
    Requires the optional `redis` Python client when RATE_LIMIT_BACKEND=redis.
    """

    _LUA_CHECK_AND_HIT = """
    local key = KEYS[1]
    local now = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local limit = tonumber(ARGV[3])
    local member = ARGV[4]
    local cutoff = now - window
    redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
    local count = redis.call('ZCARD', key)
    if count >= limit then
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        local retry = 1
        if oldest[2] then
            retry = math.floor(tonumber(oldest[2]) + window - now) + 1
        end
        return {0, math.max(1, retry)}
    end
    redis.call('ZADD', key, now, member)
    redis.call('PEXPIRE', key, math.ceil(window * 1000) + 1000)
    return {1, 0}
    """

    def __init__(self, redis_url: str, key_prefix: str = "edwise:rl", clock: Callable[[], float] = time.time):
        import redis  # optional dependency, only imported when redis backend is explicitly chosen

        self._client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
        self._client.ping()
        self._prefix = key_prefix
        self._clock = clock
        self._check_and_hit_script = self._client.register_script(self._LUA_CHECK_AND_HIT)

    def _rkey(self, namespace: str, key: str) -> str:
        return f"{self._prefix}:{namespace}:{key}"

    def check(self, namespace: str, key: str, limit: int, window: int) -> None:
        now = self._clock()
        rkey = self._rkey(namespace, key)
        pipe = self._client.pipeline()
        pipe.zremrangebyscore(rkey, "-inf", now - window)
        pipe.zcard(rkey)
        pipe.zrange(rkey, 0, 0, withscores=True)
        _, count, oldest = pipe.execute()
        if int(count) >= limit:
            retry = int(float(oldest[0][1]) + window - now) + 1 if oldest else 1
            raise RateLimitExceeded(retry)

    def hit(self, namespace: str, key: str, window: int) -> None:
        now = self._clock()
        rkey = self._rkey(namespace, key)
        pipe = self._client.pipeline()
        pipe.zremrangebyscore(rkey, "-inf", now - window)
        pipe.zadd(rkey, {f"{now}:{uuid.uuid4().hex}": now})
        pipe.pexpire(rkey, int(window * 1000) + 1000)
        pipe.execute()

    def check_and_hit(self, namespace: str, key: str, limit: int, window: int) -> None:
        now = self._clock()
        rkey = self._rkey(namespace, key)
        allowed, retry = self._check_and_hit_script(
            keys=[rkey],
            args=[now, window, limit, f"{now}:{uuid.uuid4().hex}"],
        )
        if int(allowed) == 0:
            raise RateLimitExceeded(int(retry))

    def reset(self, namespace: str, key: str) -> None:
        self._client.delete(self._rkey(namespace, key))

    def clear(self, namespace: str) -> None:
        pattern = f"{self._prefix}:{namespace}:*"
        keys = list(self._client.scan_iter(match=pattern))
        if keys:
            self._client.delete(*keys)


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: int,
        max_keys: int = 50_000,
        clock: Callable[[], float] = time.monotonic,
        name: str = "default",
        store: Optional[Any] = None,
    ):
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self.name = name
        self._clock = clock
        self._store = store
        self._events: Dict[str, Deque[float]] = {}
        self._lock = threading.Lock()

    def set_store(self, store: Optional[Any]) -> None:
        with self._lock:
            self._store = store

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
        if self._store is not None:
            self._store.check(self.name, key, self.limit, self.window)
            return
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
        if self._store is not None:
            self._store.hit(self.name, key, self.window)
            return
        now = self._clock()
        with self._lock:
            self._gc(now)
            dq = self._events.setdefault(key, deque())
            self._prune(dq, now)
            dq.append(now)

    def check_and_hit(self, key: str) -> None:
        """Count one request; raise if it exceeds the limit."""
        if self._store is not None:
            self._store.check_and_hit(self.name, key, self.limit, self.window)
            return
        now = self._clock()
        with self._lock:
            self._gc(now)
            dq = self._events.setdefault(key, deque())
            self._prune(dq, now)
            if len(dq) >= self.limit:
                raise RateLimitExceeded(self._retry_after_locked(dq, now))
            dq.append(now)

    def reset(self, key: str) -> None:
        if self._store is not None:
            self._store.reset(self.name, key)
            return
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        if self._store is not None:
            self._store.clear(self.name)
        with self._lock:
            self._events.clear()


# --- Shared limiter instances (tuned for a school-sized deployment) ---------------
# Request-rate limits (every request counts).
LOGIN_REQUESTS_PER_IP = SlidingWindowLimiter(limit=60, window_seconds=60, name="login_req_ip")
REGISTER_REQUESTS_PER_IP = SlidingWindowLimiter(limit=20, window_seconds=3600, name="register_req_ip")
REFRESH_REQUESTS_PER_IP = SlidingWindowLimiter(limit=120, window_seconds=60, name="refresh_req_ip")
# Failure counters (only failed attempts count; success resets the pair key).
LOGIN_FAILS_PER_PAIR = SlidingWindowLimiter(limit=5, window_seconds=900, name="login_fail_pair")      # ip|username
LOGIN_FAILS_PER_IP = SlidingWindowLimiter(limit=100, window_seconds=900, name="login_fail_ip")
REGISTER_FAILS_PER_PAIR = SlidingWindowLimiter(limit=5, window_seconds=3600, name="register_fail_pair")  # ip|admission_number
REGISTER_FAILS_PER_IP = SlidingWindowLimiter(limit=15, window_seconds=3600, name="register_fail_ip")
PASSWORD_FAILS_PER_USER = SlidingWindowLimiter(limit=5, window_seconds=900, name="password_fail_user")

# Per-user budgets for signed-in users on the endpoints that cost real resources (memory, CPU, database
# space) or that create content other people will see. Generous for normal use; they stop scripts and mistakes.
UPLOADS_PER_USER = SlidingWindowLimiter(limit=30, window_seconds=3600, name="uploads_user")          # assignment files, datesheets
CSV_IMPORTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=3600, name="csv_imports_user")  # marks CSV import
EXPORTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=600, name="exports_user")           # PDF / Excel reports
SIMULATOR_PER_USER = SlidingWindowLimiter(limit=120, window_seconds=60, name="simulator_user")       # what-if predictions (slider drags)
DOUBTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=3600, name="doubts_user")            # new student doubts
ANNOUNCEMENTS_PER_USER = SlidingWindowLimiter(limit=20, window_seconds=3600, name="announcements_user")  # new notices

ALL_LIMITERS = (
    LOGIN_REQUESTS_PER_IP, REGISTER_REQUESTS_PER_IP, REFRESH_REQUESTS_PER_IP,
    LOGIN_FAILS_PER_PAIR, LOGIN_FAILS_PER_IP,
    REGISTER_FAILS_PER_PAIR, REGISTER_FAILS_PER_IP, PASSWORD_FAILS_PER_USER,
    UPLOADS_PER_USER, CSV_IMPORTS_PER_USER, EXPORTS_PER_USER, SIMULATOR_PER_USER,
    DOUBTS_PER_USER, ANNOUNCEMENTS_PER_USER,
)


def configure_rate_limit_store(
    backend: str = "memory",
    storage_url: Optional[str] = None,
    engine: Optional[Any] = None,
) -> Optional[Any]:
    """Attach a shared atomic store (database or redis) to all application limiters."""
    normalized = (backend or "memory").strip().lower()
    if storage_url and storage_url.lower().startswith(("redis://", "rediss://")):
        normalized = "redis"

    store = None
    if normalized == "redis":
        if not storage_url:
            raise ValueError("RATE_LIMIT_STORAGE_URL is required when RATE_LIMIT_BACKEND=redis")
        store = RedisRateLimitStore(storage_url)
    elif normalized == "database":
        if engine is None:
            raise ValueError("SQLAlchemy engine is required when RATE_LIMIT_BACKEND=database")
        store = DatabaseRateLimitStore(engine)

    for lim in ALL_LIMITERS:
        lim.set_store(store)
    return store


def reset_all_limiters() -> None:
    """Test helper."""
    for lim in ALL_LIMITERS:
        lim.clear()
