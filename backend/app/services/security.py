import base64
from collections import defaultdict, deque
import hashlib
import hmac
import os
import re
import threading
import time
import uuid

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from sqlalchemy.orm import Session

from app.models.auth import SecurityAuditLog

_SCRYPT_N = 2**15
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_LEN = 32
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RateLimitExceededError(Exception):
    """Raised when a caller exceeds the configured authentication rate limit."""

    def __init__(self, message: str = "Too many requests. Please try again later."):
        super().__init__(message)
        self.message = message


class InMemoryRateLimiter:
    """Process-local sliding-window rate limiter.

    Note: In multi-worker or multi-instance deployments, each process tracks its own
    window; distributed rate limiting (e.g. Redis) is deferred beyond Phase 16.
    """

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
                raise RateLimitExceededError()
            dq.append(now)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()


auth_rate_limiter = InMemoryRateLimiter()


def normalize_email(email: str) -> str:
    cleaned = email.strip().lower()
    if not cleaned or len(cleaned) > 320 or not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid email address.")
    return cleaned


def validate_password_strength(password: str) -> None:
    if len(password) < 10 or len(password) > 128:
        raise ValueError("Password must be between 10 and 128 characters.")
    if not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        raise ValueError("Password must contain at least one letter and one digit.")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    kdf = Scrypt(salt=salt, length=_SCRYPT_LEN, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P)
    dk = kdf.derive(password.encode("utf-8"))
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${dk_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_b64, dk_b64 = stored_hash.split("$", 5)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
        kdf = Scrypt(salt=salt, length=len(expected), n=int(n_s), r=int(r_s), p=int(p_s))
        kdf.verify(password.encode("utf-8"), expected)
        return True
    except (ValueError, InvalidKey):
        return False


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def record_audit_event(
    db: Session,
    *,
    event_type: str,
    actor_user_id: uuid.UUID | None = None,
    target_user_id: uuid.UUID | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    success: bool = True,
    detail: str | None = None,
    ip_address: str | None = None,
    commit: bool = True,
) -> SecurityAuditLog:
    entry = SecurityAuditLog(
        event_type=event_type,
        actor_user_id=actor_user_id,
        target_user_id=target_user_id,
        resource_type=resource_type,
        resource_id=resource_id,
        success=success,
        detail=detail,
        ip_address=ip_address,
    )
    db.add(entry)
    if commit:
        db.commit()
    else:
        db.flush()
    return entry
