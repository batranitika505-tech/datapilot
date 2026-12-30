from typing import Sequence
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.connection import DatabaseConnection
from app.services.connection_manager import ConnectionTestResult, connection_manager
from app.services.crypto import CryptoError, encrypt_secret


class ConnectionServiceError(Exception):
    """Base exception for database connection management errors."""


class ConnectionNotFoundError(ConnectionServiceError):
    """Raised when a requested connection ID does not exist."""


class ConnectionConflictError(ConnectionServiceError):
    """Raised when a connection name already exists."""


class ConnectionConfigurationError(ConnectionServiceError):
    """Raised when encryption configuration or connection parameters are invalid."""


class ConnectionPersistenceError(ConnectionServiceError):
    """Raised when persisting or deleting connection metadata fails."""


def create_connection(
    db: Session,
    *,
    name: str,
    host: str,
    port: int,
    database_name: str,
    username: str,
    password: str,
    execution_username: str | None = None,
    execution_password: str | None = None,
    ssl_mode: str | None = None,
    db_type: str = "postgresql",
    owner_id: uuid.UUID | None = None,
) -> DatabaseConnection:
    """Register a new external PostgreSQL connection with encrypted password."""
    try:
        encrypted_password = encrypt_secret(password)
        encrypted_exec_password = (
            encrypt_secret(execution_password) if execution_password is not None else None
        )
    except (CryptoError, ValueError) as exc:
        raise ConnectionConfigurationError(str(exc)) from exc

    if (execution_username is None) != (encrypted_exec_password is None):
        raise ConnectionConfigurationError(
            "Both execution_username and execution_password must be provided together."
        )

    conn = DatabaseConnection(
        owner_id=owner_id,
        name=name,
        db_type=db_type,
        host=host,
        port=port,
        database_name=database_name,
        username=username,
        encrypted_password=encrypted_password,
        execution_username=execution_username,
        encrypted_execution_password=encrypted_exec_password,
        ssl_mode=ssl_mode,
        status="untested",
    )

    try:
        db.add(conn)
        db.commit()
        db.refresh(conn)
        return conn
    except IntegrityError as exc:
        db.rollback()
        raise ConnectionConflictError("A connection with this name already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ConnectionPersistenceError("Failed to save database connection.") from exc


def list_connections(
    db: Session, *, owner_id: uuid.UUID | None = None
) -> Sequence[DatabaseConnection]:
    """List registered database connections ordered by created_at descending."""
    statement = select(DatabaseConnection).order_by(DatabaseConnection.created_at.desc())
    if owner_id is not None:
        statement = statement.where(DatabaseConnection.owner_id == owner_id)
    try:
        return db.execute(statement).scalars().all()
    except SQLAlchemyError as exc:
        raise ConnectionPersistenceError("Failed to retrieve database connections.") from exc


def get_connection(
    db: Session, connection_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> DatabaseConnection:
    """Retrieve a registered database connection by ID, raising ConnectionNotFoundError if absent."""
    try:
        conn = db.get(DatabaseConnection, connection_id)
    except SQLAlchemyError as exc:
        raise ConnectionPersistenceError("Failed to retrieve database connection.") from exc

    if conn is None or (owner_id is not None and conn.owner_id != owner_id):
        raise ConnectionNotFoundError("Database connection not found.")
    return conn


def update_connection(
    db: Session,
    connection_id: uuid.UUID,
    *,
    name: str | None = None,
    host: str | None = None,
    port: int | None = None,
    database_name: str | None = None,
    username: str | None = None,
    password: str | None = None,
    execution_username: str | None = None,
    execution_password: str | None = None,
    ssl_mode: str | None = None,
    clear_ssl_mode: bool = False,
    owner_id: uuid.UUID | None = None,
) -> DatabaseConnection:
    """
    Update connection settings or rotate credentials.
    Invalidates any cached external engine whenever parameters or credentials change.
    """
    conn = get_connection(db, connection_id, owner_id=owner_id)

    endpoint_changed = False
    target_changed = False
    if name is not None:
        conn.name = name
    if host is not None and host != conn.host:
        conn.host = host
        endpoint_changed = True
        target_changed = True
    if port is not None and port != conn.port:
        conn.port = port
        endpoint_changed = True
        target_changed = True
    if database_name is not None and database_name != conn.database_name:
        conn.database_name = database_name
        endpoint_changed = True
        target_changed = True
    if username is not None and username != conn.username:
        conn.username = username
        endpoint_changed = True
    if clear_ssl_mode:
        if conn.ssl_mode is not None:
            conn.ssl_mode = None
            endpoint_changed = True
    elif ssl_mode is not None and ssl_mode != conn.ssl_mode:
        conn.ssl_mode = ssl_mode
        endpoint_changed = True

    if password is not None:
        try:
            conn.encrypted_password = encrypt_secret(password)
        except (CryptoError, ValueError) as exc:
            raise ConnectionConfigurationError(str(exc)) from exc
        endpoint_changed = True

    if execution_username is not None:
        conn.execution_username = execution_username
    if execution_password is not None:
        try:
            conn.encrypted_execution_password = encrypt_secret(execution_password)
        except (CryptoError, ValueError) as exc:
            raise ConnectionConfigurationError(str(exc)) from exc

    if endpoint_changed:
        conn.status = "untested"
        conn.last_error_category = None

    if target_changed:
        from app.models.schema_metadata import DiscoveredSchema
        conn.schema_fingerprint = None
        conn.last_refreshed_at = None
        for old_schema in db.execute(
            select(DiscoveredSchema).where(DiscoveredSchema.connection_id == connection_id)
        ).scalars().all():
            db.delete(old_schema)

    try:
        db.commit()
        db.refresh(conn)
    except IntegrityError as exc:
        db.rollback()
        raise ConnectionConflictError("A connection with this name already exists.") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise ConnectionPersistenceError("Failed to update database connection.") from exc

    if endpoint_changed:
        connection_manager.invalidate(connection_id)

    from app.services.query_execution import query_engine_pool
    query_engine_pool.invalidate_external(connection_id)

    return conn


def delete_connection(
    db: Session, connection_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> None:
    """Delete a registered connection, its encrypted secret, and any cached engine."""
    conn = get_connection(db, connection_id, owner_id=owner_id)
    try:
        db.delete(conn)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise ConnectionPersistenceError("Failed to delete database connection.") from exc

    connection_manager.invalidate(connection_id)
    from app.services.query_execution import query_engine_pool
    query_engine_pool.invalidate_external(connection_id)


def test_connection(
    db: Session,
    connection_id: uuid.UUID,
    connect_timeout: int | None = None,
    *,
    owner_id: uuid.UUID | None = None,
) -> ConnectionTestResult:
    """
    Test connectivity for a registered connection and persist test status/timestamp.
    """
    conn = get_connection(db, connection_id, owner_id=owner_id)
    result = connection_manager.test_connection(conn, connect_timeout=connect_timeout)

    conn.status = result.status
    conn.last_tested_at = result.tested_at
    conn.last_error_category = result.error_category

    try:
        db.commit()
        db.refresh(conn)
    except SQLAlchemyError as exc:
        db.rollback()
        raise ConnectionPersistenceError("Failed to update connection test status.") from exc

    return result
