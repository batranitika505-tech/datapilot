"""Rate limiting backends (atomic Redis Lua sliding window and process-local memory)."""

from __future__ import annotations

from collections import defaultdict, deque
import logging
import math
import threading
import time
from typing import Protocol
import uuid

import redis
from redis.exceptions import RedisError

from app.config import Settings, settings

logger = logging.getLogger(__name__)


class RateLimitExceededError(Exception):
    """Raised when a caller exceeds the configured authentication rate limit."""

    def __init__(
        self,
        message: str = "Too many requests. Please try again later.",
        *,
        retry_after_seconds: int = 1,
    ):
        super().__init__(message)
        self.message = message
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class RateLimitBackendUnavailableError(Exception):
    """Raised when the required distributed rate-limiting backend is unavailable."""

    def __init__(
        self,
        message: str = "Rate-limiting service is temporarily unavailable.",
    ):
        super().__init__(message)
        self.message = message


class RateLimiterBackend(Protocol):
    def check(self, key: str, *, max_attempts: int, window_seconds: int) -> None: ...
    def clear(self) -> None: ...
    def ping(self) -> bool: ...
    def close(self) -> None: ...


class InMemoryRateLimiter:
    """Process-local sliding-window rate limiter for unit tests and local single-worker dev."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, *, max_attempts: int, window_seconds: int) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._events[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= max_attempts:
                oldest = dq[0]
                retry_after = max(1, math.ceil((oldest + window_seconds) - now))
                raise RateLimitExceededError(retry_after_seconds=retry_after)
            dq.append(now)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    def ping(self) -> bool:
        return True

    def close(self) -> None:
        return None


# Atomic sliding-window rate limiter using Redis server TIME + ZSET + PEXPIRE.
# KEYS[1] = namespaced rate-limit key
# ARGV[1] = window_ms (integer > 0)
# ARGV[2] = max_attempts (integer >= 1)
# ARGV[3] = unique request member ID
# Returns {allowed (1|0), current_count, retry_after_seconds}
_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local max_attempts = tonumber(ARGV[2])
local member = ARGV[3]

local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff_ms = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff_ms)
local count = redis.call('ZCARD', key)

if count >= max_attempts then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local retry_after_s = 1
    if oldest and oldest[2] then
        local reset_ms = tonumber(oldest[2]) + window_ms - now_ms
        retry_after_s = math.max(1, math.ceil(reset_ms / 1000))
    end
    redis.call('PEXPIRE', key, window_ms)
    return {0, count, retry_after_s}
end

redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms)
return {1, count + 1, 0}
"""


def format_rate_limit_key(prefix: str, key: str) -> str:
    """Build namespaced key `<prefix>:<policy>:<identity>` without leaking raw secrets."""
    clean_prefix = (prefix or "datapilot:ratelimit").strip(":")
    clean_key = (key or "default:unknown").strip()
    if ":" in clean_key:
        policy, identity = clean_key.split(":", 1)
    else:
        policy, identity = "default", clean_key
    policy_part = policy.strip() or "default"
    identity_part = identity.strip() or "unknown"
    return f"{clean_prefix}:{policy_part}:{identity_part}"


class RedisRateLimiter:
    """Distributed sliding-window rate limiter backed by atomic Redis Lua execution."""

    def __init__(
        self,
        redis_url: str,
        *,
        key_prefix: str = "datapilot:ratelimit",
        connect_timeout_seconds: float = 2.0,
        socket_timeout_seconds: float = 2.0,
        max_connections: int = 20,
        client: redis.Redis | None = None,
    ) -> None:
        self._key_prefix = key_prefix
        self._owns_pool = client is None
        if client is not None:
            self._client = client
            self._pool = None
        else:
            self._pool = redis.ConnectionPool.from_url(
                redis_url,
                max_connections=max_connections,
                socket_connect_timeout=connect_timeout_seconds,
                socket_timeout=socket_timeout_seconds,
                decode_responses=True,
            )
            self._client = redis.Redis(connection_pool=self._pool)
        self._script = self._client.register_script(_SLIDING_WINDOW_LUA)

    def _namespaced_key(self, key: str) -> str:
        return format_rate_limit_key(self._key_prefix, key)

    def check(self, key: str, *, max_attempts: int, window_seconds: int) -> None:
        namespaced = self._namespaced_key(key)
        window_ms = max(1, int(window_seconds)) * 1000
        member = uuid.uuid4().hex
        try:
            result = self._script(
                keys=[namespaced],
                args=[window_ms, int(max_attempts), member],
            )
        except RedisError as exc:
            logger.warning("Redis rate-limit check failed (%s)", type(exc).__name__)
            raise RateLimitBackendUnavailableError() from exc

        allowed = int(result[0]) if result else 0
        retry_after_s = int(result[2]) if result and len(result) > 2 else 1
        if allowed != 1:
            raise RateLimitExceededError(retry_after_seconds=retry_after_s)

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except RedisError as exc:
            logger.warning("Redis readiness ping failed (%s)", type(exc).__name__)
            raise RateLimitBackendUnavailableError() from exc

    def clear(self) -> None:
        """Delete keys under this limiter's namespace (intended for test cleanup)."""
        pattern = f"{self._key_prefix.strip(':')}:*"
        try:
            batch: list[str] = []
            for k in self._client.scan_iter(match=pattern, count=200):
                batch.append(k)
                if len(batch) >= 200:
                    self._client.delete(*batch)
                    batch.clear()
            if batch:
                self._client.delete(*batch)
        except RedisError as exc:
            logger.warning("Redis rate-limit clear failed (%s)", type(exc).__name__)
            raise RateLimitBackendUnavailableError() from exc

    def close(self) -> None:
        if self._owns_pool and self._pool is not None:
            try:
                self._pool.disconnect()
            except Exception:
                pass


def resolve_rate_limit_backend_name(cfg: Settings | None = None) -> str:
    active = cfg or settings
    if active.RATE_LIMIT_BACKEND == "redis":
        return "redis"
    if active.RATE_LIMIT_BACKEND == "memory":
        if active.APP_ENV == "production":
            raise ValueError("In-memory rate limiting is not permitted in production.")
        return "memory"
    return "redis" if active.APP_ENV == "production" else "memory"


def create_rate_limiter_from_settings(cfg: Settings | None = None) -> RateLimiterBackend:
    active = cfg or settings
    backend_name = resolve_rate_limit_backend_name(active)
    if backend_name == "redis":
        return RedisRateLimiter(
            active.REDIS_URL,
            key_prefix=active.REDIS_KEY_PREFIX,
            connect_timeout_seconds=active.REDIS_CONNECT_TIMEOUT_SECONDS,
            socket_timeout_seconds=active.REDIS_SOCKET_TIMEOUT_SECONDS,
            max_connections=active.REDIS_MAX_CONNECTIONS,
        )
    return InMemoryRateLimiter()


class ManagedAuthRateLimiter:
    """Lazy/lifespan-managed rate-limiter facade preserving `auth_rate_limiter` API."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._backend: RateLimiterBackend | None = None
        self._backend_name: str | None = None

    def _ensure_backend(self) -> RateLimiterBackend:
        desired = resolve_rate_limit_backend_name(settings)
        with self._lock:
            if self._backend is None or self._backend_name != desired:
                if self._backend is not None:
                    self._backend.close()
                self._backend = create_rate_limiter_from_settings(settings)
                self._backend_name = desired
            return self._backend

    @property
    def backend_name(self) -> str:
        return resolve_rate_limit_backend_name(settings)

    def startup(self) -> bool:
        backend = self._ensure_backend()
        try:
            return backend.ping()
        except RateLimitBackendUnavailableError:
            logger.warning("Configured rate-limit backend (%s) is unavailable at startup.", self.backend_name)
            return False

    def check(self, key: str, *, max_attempts: int, window_seconds: int) -> None:
        backend = self._ensure_backend()
        backend.check(key, max_attempts=max_attempts, window_seconds=window_seconds)

    def clear(self) -> None:
        backend = self._ensure_backend()
        backend.clear()

    def ping(self) -> bool:
        backend = self._ensure_backend()
        return backend.ping()

    def close(self) -> None:
        with self._lock:
            if self._backend is not None:
                self._backend.close()
                self._backend = None
                self._backend_name = None
