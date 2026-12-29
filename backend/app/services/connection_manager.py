from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import logging
import threading
import uuid

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL
from sqlalchemy.exc import SQLAlchemyError

from app.models.connection import DatabaseConnection
from app.services.crypto import CryptoError, decrypt_secret

logger = logging.getLogger(__name__)

DEFAULT_CONNECT_TIMEOUT = 5
SUPPORTED_SSL_MODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)


class ExternalConnectionError(Exception):
    """Safe, sanitized error raised when connecting to an external database fails."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


@dataclass(frozen=True)
class ConnectionTestResult:
    success: bool
    status: str
    error_category: str | None
    message: str
    tested_at: datetime
    server_version: str | None = None


def build_external_url(
    host: str,
    port: int,
    database_name: str,
    username: str,
    password: str,
    ssl_mode: str | None = None,
) -> URL:
    """Safely construct a PostgreSQL SQLAlchemy URL without string interpolation."""
    query: dict[str, str] = {}
    if ssl_mode:
        query["sslmode"] = ssl_mode

    return URL.create(
        drivername="postgresql+psycopg",
        username=username,
        password=password,
        host=host,
        port=port,
        database=database_name,
        query=query,
    )


def classify_driver_error(exc: Exception) -> tuple[str, str]:
    """
    Map a raw SQLAlchemy/psycopg exception into a safe error category and message.
    Never includes credentials, hostnames, or raw driver strings in the returned message.
    """
    orig = getattr(exc, "orig", exc)
    sqlstate = getattr(orig, "sqlstate", None)
    raw_msg = str(orig).lower()

    if sqlstate in ("28P01", "28000") or "password authentication failed" in raw_msg or "authentication failed" in raw_msg:
        return ("authentication_failed", "Authentication failed for the configured database credentials.")

    if sqlstate == "3D000" or ("database" in raw_msg and "does not exist" in raw_msg):
        return ("unknown_database", "The target database does not exist on the server.")

    if sqlstate == "42501" or "permission denied" in raw_msg:
        return ("permission_denied", "Database user lacks required permissions.")

    if "ssl" in raw_msg or "certificate" in raw_msg or "tlsv1" in raw_msg:
        return ("ssl_error", "SSL/TLS connection negotiation failed.")

    if "timeout" in raw_msg or "timed out" in raw_msg:
        return ("connection_timeout", "Connection to the external database timed out.")

    if (
        "could not translate host name" in raw_msg
        or "nodename nor servname" in raw_msg
        or "name or service not known" in raw_msg
        or "no route to host" in raw_msg
        or "network is unreachable" in raw_msg
    ):
        return ("unreachable_host", "The database host could not be reached.")

    if "connection refused" in raw_msg or "is the server running" in raw_msg:
        return ("server_unavailable", "The database server is unavailable or refusing connections.")

    return ("connection_failed", "Failed to connect to the external database.")


def _credential_signature(conn: DatabaseConnection) -> str:
    """Compute a non-secret signature of connection parameters for cache invalidation."""
    payload = "|".join(
        [
            conn.host,
            str(conn.port),
            conn.database_name,
            conn.username,
            conn.encrypted_password,
            conn.ssl_mode or "",
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ConnectionManager:
    """
    Manages isolated SQLAlchemy engines for external analytical PostgreSQL databases.

    Ensures:
    - Separate engines per registered connection (never shared with the app DB).
    - Bounded connection pools and explicit connect timeouts.
    - Read-only transaction defaults for metadata inspection.
    - Automatic cache invalidation on credential/setting changes and deletion.
    """

    def __init__(self, connect_timeout: int = DEFAULT_CONNECT_TIMEOUT):
        self._connect_timeout = connect_timeout
        self._lock = threading.Lock()
        self._engines: dict[uuid.UUID, tuple[str, Engine]] = {}

    def _create_engine(
        self,
        host: str,
        port: int,
        database_name: str,
        username: str,
        password: str,
        ssl_mode: str | None = None,
        connect_timeout: int | None = None,
    ) -> Engine:
        url = build_external_url(
            host=host,
            port=port,
            database_name=database_name,
            username=username,
            password=password,
            ssl_mode=ssl_mode,
        )
        timeout = connect_timeout if connect_timeout is not None else self._connect_timeout
        return create_engine(
            url,
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=3,
            pool_timeout=10,
            pool_recycle=1800,
            connect_args={
                "connect_timeout": timeout,
                "options": "-c default_transaction_read_only=on",
            },
        )

    def get_engine(self, conn: DatabaseConnection) -> Engine:
        """
        Return a cached engine for the given DatabaseConnection, or create a new one.
        Automatically replaces and disposes any stale engine if parameters or credentials changed.
        """
        sig = _credential_signature(conn)
        with self._lock:
            cached = self._engines.get(conn.id)
            if cached is not None:
                cached_sig, cached_engine = cached
                if cached_sig == sig:
                    return cached_engine
                # Credentials or host/port/db changed: dispose stale engine
                cached_engine.dispose()
                del self._engines[conn.id]

        # Decrypt credentials outside the lock only when creating a new engine
        password = decrypt_secret(conn.encrypted_password)
        new_engine = self._create_engine(
            host=conn.host,
            port=conn.port,
            database_name=conn.database_name,
            username=conn.username,
            password=password,
            ssl_mode=conn.ssl_mode,
        )

        with self._lock:
            existing = self._engines.get(conn.id)
            if existing is not None:
                existing_sig, existing_engine = existing
                if existing_sig == sig:
                    new_engine.dispose()
                    return existing_engine
                existing_engine.dispose()
            self._engines[conn.id] = (sig, new_engine)
            return new_engine

    def invalidate(self, connection_id: uuid.UUID) -> None:
        """Dispose and remove any cached engine for a connection."""
        with self._lock:
            cached = self._engines.pop(connection_id, None)
        if cached is not None:
            _, cached_engine = cached
            cached_engine.dispose()

    def dispose_all(self) -> None:
        """Dispose all cached external engines (called on application shutdown)."""
        with self._lock:
            entries = list(self._engines.values())
            self._engines.clear()
        for _, cached_engine in entries:
            cached_engine.dispose()

    def test_connection(
        self,
        conn: DatabaseConnection,
        connect_timeout: int | None = None,
    ) -> ConnectionTestResult:
        """
        Test connectivity to an external PostgreSQL database using a lightweight query.
        Disposes temporary test engines on failure to prevent resource leaks.
        """
        tested_at = datetime.now(timezone.utc)
        try:
            password = decrypt_secret(conn.encrypted_password)
        except CryptoError:
            logger.warning("Credential decryption failed for connection_id=%s", conn.id)
            return ConnectionTestResult(
                success=False,
                status="failed",
                error_category="credential_decryption_failed",
                message="Stored database credentials could not be decrypted.",
                tested_at=tested_at,
            )

        temp_engine = self._create_engine(
            host=conn.host,
            port=conn.port,
            database_name=conn.database_name,
            username=conn.username,
            password=password,
            ssl_mode=conn.ssl_mode,
            connect_timeout=connect_timeout,
        )
        try:
            with temp_engine.connect() as db_conn:
                db_conn.execute(text("SELECT 1"))
                version_row = db_conn.execute(text("SHOW server_version")).scalar()
                server_version = str(version_row) if version_row is not None else None
            return ConnectionTestResult(
                success=True,
                status="connected",
                error_category=None,
                message="Successfully connected to the external PostgreSQL database.",
                tested_at=tested_at,
                server_version=server_version,
            )
        except SQLAlchemyError as exc:
            category, safe_message = classify_driver_error(exc)
            logger.warning(
                "External connection test failed for connection_id=%s category=%s exc_type=%s",
                conn.id,
                category,
                type(exc).__name__,
            )
            return ConnectionTestResult(
                success=False,
                status="failed",
                error_category=category,
                message=safe_message,
                tested_at=tested_at,
            )
        finally:
            temp_engine.dispose()


connection_manager = ConnectionManager()
