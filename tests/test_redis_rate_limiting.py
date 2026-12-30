from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
import redis
from redis.exceptions import AuthenticationError, ConnectionError as RedisConnectionError, TimeoutError as RedisTimeoutError

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings, settings
from app.main import app as fastapi_app
from app.services.rate_limit import (
    InMemoryRateLimiter,
    RateLimitBackendUnavailableError,
    RateLimitExceededError,
    RedisRateLimiter,
    format_rate_limit_key,
    resolve_rate_limit_backend_name,
)
from app.services.security import auth_rate_limiter

try:
    from tests.fixtures import DatasetAPITestBase
except ImportError:
    from fixtures import DatasetAPITestBase


def _get_test_redis_url() -> str:
    return os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")


def _redis_is_available(url: str) -> bool:
    client = redis.Redis.from_url(url, socket_connect_timeout=1.0, socket_timeout=1.0)
    try:
        return bool(client.ping())
    except Exception:
        return False
    finally:
        client.close()


class TestRateLimitingUnitAndFailureHandling(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        cls.init_test_database()
        cls.client = TestClient(fastapi_app)

    @classmethod
    def tearDownClass(cls):
        auth_rate_limiter.close()
        cls.teardown_test_database()

    def test_production_config_requires_redis_and_rejects_memory(self):
        prod_auto = Settings(
            DATABASE_URL="postgresql+psycopg://postgres:pw@localhost:5432/db",
            APP_ENV="production",
            RATE_LIMIT_BACKEND="auto",
            REDIS_URL="redis://localhost:6379/0",
        )
        self.assertEqual(resolve_rate_limit_backend_name(prod_auto), "redis")

        with self.assertRaises(ValueError):
            Settings(
                DATABASE_URL="postgresql+psycopg://postgres:pw@localhost:5432/db",
                APP_ENV="production",
                RATE_LIMIT_BACKEND="memory",
            )

        with self.assertRaises(ValueError):
            Settings(
                DATABASE_URL="postgresql+psycopg://postgres:pw@localhost:5432/db",
                APP_ENV="production",
                RATE_LIMIT_BACKEND="redis",
                REDIS_URL="http://invalid-scheme:6379",
            )

    def test_namespaced_key_formatting_never_contains_secrets(self):
        key = format_rate_limit_key("datapilot:ratelimit", "login:127.0.0.1")
        self.assertEqual(key, "datapilot:ratelimit:login:127.0.0.1")
        self.assertNotIn("password", key)
        self.assertNotIn("token", key)

    def test_in_memory_limiter_basic_and_retry_after(self):
        lim = InMemoryRateLimiter()
        lim.check("login:10.0.0.1", max_attempts=2, window_seconds=10)
        lim.check("login:10.0.0.1", max_attempts=2, window_seconds=10)
        with self.assertRaises(RateLimitExceededError) as ctx:
            lim.check("login:10.0.0.1", max_attempts=2, window_seconds=10)
        self.assertGreaterEqual(ctx.exception.retry_after_seconds, 1)
        # Different identity & policy are independent
        lim.check("login:10.0.0.2", max_attempts=2, window_seconds=10)
        lim.check("register:10.0.0.1", max_attempts=2, window_seconds=10)

    def test_redis_failures_raise_503_without_fallback_or_secret_leak(self):
        secret_pw = "SuperSecretRedisPass999"
        secret_host = "internal-redis.prod.local"
        bad_url = f"redis://:{secret_pw}@{secret_host}:6399/0"

        # 1. Connection/timeout/auth failures on RedisRateLimiter
        for exc_cls in (RedisConnectionError, RedisTimeoutError, AuthenticationError):
            lim = RedisRateLimiter(bad_url, key_prefix="datapilot:test_fail")
            try:
                with patch.object(lim, "_script", side_effect=exc_cls(f"failed connecting to {secret_host} with {secret_pw}")):
                    with self.assertRaises(RateLimitBackendUnavailableError) as ctx:
                        lim.check("login:1.2.3.4", max_attempts=5, window_seconds=60)
                    self.assertNotIn(secret_pw, str(ctx.exception))
                    self.assertNotIn(secret_host, str(ctx.exception))
            finally:
                lim.close()

        # 2. Startup/API unavailability returns HTTP 503 for /health/ready and auth endpoints
        auth_rate_limiter.close()
        with patch.object(settings, "RATE_LIMIT_BACKEND", "redis"), patch.object(
            settings, "REDIS_URL", bad_url
        ), patch.object(settings, "REDIS_CONNECT_TIMEOUT_SECONDS", 0.2), patch.object(
            settings, "REDIS_SOCKET_TIMEOUT_SECONDS", 0.2
        ):
            auth_rate_limiter.close()
            self.assertFalse(auth_rate_limiter.startup())

            ready_resp = self.client.get("/health/ready")
            self.assertEqual(ready_resp.status_code, 503)
            self.assertNotIn(secret_pw, ready_resp.text)
            self.assertNotIn(secret_host, ready_resp.text)

            for path, body in [
                ("/api/auth/login", {"email": "a@example.com", "password": "Password123!"}),
                (
                    "/api/auth/register",
                    {"email": "a@example.com", "password": "Password123!", "display_name": "A"},
                ),
                ("/api/auth/reset-password", {"token": "tok1234567890abcdef123456", "new_password": "Password123!"}),
            ]:
                resp = self.client.post(path, json=body)
                self.assertEqual(resp.status_code, 503, f"Expected 503 on {path}, got {resp.status_code}")
                self.assertNotIn(secret_pw, resp.text)
                self.assertNotIn(secret_host, resp.text)

        auth_rate_limiter.close()


class TestRedisDistributedRateLimitingIntegration(unittest.TestCase, DatasetAPITestBase):
    @classmethod
    def setUpClass(cls):
        cls.redis_url = _get_test_redis_url()
        if not _redis_is_available(cls.redis_url):
            raise unittest.SkipTest(f"Redis is not reachable at {cls.redis_url}")
        cls.init_test_database()
        cls.client = TestClient(fastapi_app)

    @classmethod
    def tearDownClass(cls):
        auth_rate_limiter.close()
        cls.teardown_test_database()

    def _make_limiter(self, prefix: str) -> RedisRateLimiter:
        return RedisRateLimiter(
            self.redis_url,
            key_prefix=prefix,
            connect_timeout_seconds=2.0,
            socket_timeout_seconds=2.0,
        )

    def test_basic_sliding_window_ttl_and_namespace_isolation(self):
        prefix = f"datapilot:test_basic_{uuid.uuid4().hex[:8]}"
        lim = self._make_limiter(prefix)
        raw_client = redis.Redis.from_url(self.redis_url, decode_responses=True)
        try:
            self.assertTrue(lim.ping())

            # First & within-limit requests allowed
            lim.check("login:192.0.2.10", max_attempts=3, window_seconds=2)
            lim.check("login:192.0.2.10", max_attempts=3, window_seconds=2)
            lim.check("login:192.0.2.10", max_attempts=3, window_seconds=2)

            # Exceeding limit rejected with Retry-After >= 1
            with self.assertRaises(RateLimitExceededError) as ctx:
                lim.check("login:192.0.2.10", max_attempts=3, window_seconds=2)
            self.assertGreaterEqual(ctx.exception.retry_after_seconds, 1)

            # Key exists with automatic TTL
            redis_key = f"{prefix}:login:192.0.2.10"
            pttl = raw_client.pttl(redis_key)
            self.assertGreater(pttl, 0)
            self.assertLessEqual(pttl, 2500)

            # Different identity and policy remain independent
            lim.check("login:192.0.2.11", max_attempts=3, window_seconds=2)
            lim.check("register:192.0.2.10", max_attempts=3, window_seconds=2)

            # Window expiry allows requests again
            time.sleep(2.15)
            lim.check("login:192.0.2.10", max_attempts=3, window_seconds=2)
        finally:
            lim.clear()
            lim.close()
            raw_client.close()

    def test_distributed_shared_counters_across_independent_workers_and_restart(self):
        prefix = f"datapilot:test_dist_{uuid.uuid4().hex[:8]}"
        worker_a = self._make_limiter(prefix)
        worker_b = self._make_limiter(prefix)
        try:
            # Worker A consumes 3 of 5 allowed attempts
            for _ in range(3):
                worker_a.check("login:198.51.100.7", max_attempts=5, window_seconds=30)

            # Worker B sees the same counter and allows only 2 more
            worker_b.check("login:198.51.100.7", max_attempts=5, window_seconds=30)
            worker_b.check("login:198.51.100.7", max_attempts=5, window_seconds=30)

            # 6th request on Worker B is rejected
            with self.assertRaises(RateLimitExceededError):
                worker_b.check("login:198.51.100.7", max_attempts=5, window_seconds=30)

            # Restarting Worker A does NOT reset the shared Redis limit
            worker_a.close()
            worker_a_restarted = self._make_limiter(prefix)
            try:
                with self.assertRaises(RateLimitExceededError):
                    worker_a_restarted.check("login:198.51.100.7", max_attempts=5, window_seconds=30)
            finally:
                worker_a_restarted.clear()
                worker_a_restarted.close()
        finally:
            worker_b.close()

    def test_atomic_concurrency_across_workers(self):
        prefix = f"datapilot:test_conc_{uuid.uuid4().hex[:8]}"
        workers = [self._make_limiter(prefix) for _ in range(4)]
        try:
            def _attempt(idx: int) -> bool:
                try:
                    workers[idx % len(workers)].check(
                        "login:203.0.113.99",
                        max_attempts=5,
                        window_seconds=30,
                    )
                    return True
                except RateLimitExceededError:
                    return False

            with ThreadPoolExecutor(max_workers=12) as pool:
                outcomes = list(pool.map(_attempt, range(24)))

            self.assertEqual(outcomes.count(True), 5)
            self.assertEqual(outcomes.count(False), 19)
        finally:
            workers[0].clear()
            for w in workers:
                w.close()

    def test_api_readiness_and_untrusted_forwarded_header_cannot_bypass(self):
        prefix = f"datapilot:test_api_{uuid.uuid4().hex[:8]}"
        auth_rate_limiter.close()
        with patch.object(settings, "RATE_LIMIT_BACKEND", "redis"), patch.object(
            settings, "REDIS_URL", self.redis_url
        ), patch.object(settings, "REDIS_KEY_PREFIX", prefix), patch.object(
            settings, "AUTH_RATE_LIMIT_MAX_ATTEMPTS", 3
        ), patch.object(settings, "AUTH_RATE_LIMIT_WINDOW_SECONDS", 30):
            auth_rate_limiter.close()
            try:
                ready = self.client.get("/health/ready")
                self.assertEqual(ready.status_code, 200)
                self.assertEqual(
                    ready.json(),
                    {"status": "ready", "database": "connected", "rate_limiter": "redis"},
                )

                # Spoofing X-Forwarded-For on each request must NOT bypass client-IP rate limit
                for i in range(3):
                    r = self.client.post(
                        "/api/auth/login",
                        json={"email": "nobody@example.com", "password": "WrongPassword123!"},
                        headers={"X-Forwarded-For": f"10.0.0.{i + 1}"},
                    )
                    self.assertEqual(r.status_code, 401)

                blocked = self.client.post(
                    "/api/auth/login",
                    json={"email": "nobody@example.com", "password": "WrongPassword123!"},
                    headers={"X-Forwarded-For": "203.0.113.250"},
                )
                self.assertEqual(blocked.status_code, 429)
                self.assertIn("Retry-After", blocked.headers)
            finally:
                auth_rate_limiter.clear()
                auth_rate_limiter.close()


if __name__ == "__main__":
    unittest.main()
