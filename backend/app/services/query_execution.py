from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import logging
import math
import threading
import time as time_mod
from typing import Any
import uuid

from pglast import ast, parse_sql
from pglast.parser import ParseError
from pglast.visitors import Visitor
from psycopg import Error as PsycopgError
from sqlalchemy import Text, cast, create_engine, func, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, load_only

from app.config import settings
from app.models.connection import DatabaseConnection
from app.models.dataset_import import DatasetImport
from app.models.investigation import Investigation
from app.models.query_execution import QueryExecution
from app.models.schema_metadata import DiscoveredTable
from app.schemas.query import QueryExecutionResponse, RerunEligibility
from app.services.chart_selection import build_visualization
from app.services.connection import ConnectionNotFoundError, get_connection
from app.services.connection_manager import build_external_url, classify_driver_error
from app.services.crypto import CryptoError, decrypt_secret
from app.services.generated_sql_validation import validate_generated_sql_against_schema
from app.services.sql_validation import (
    SQLValidationError,
    prepare_psycopg_parameters,
    validate_read_only_sql,
)

logger = logging.getLogger(__name__)


class QueryServiceError(Exception):
    """Base exception for query execution service."""

    def __init__(self, category: str, message: str, execution_id: uuid.UUID | None = None):
        super().__init__(message)
        self.category = category
        self.message = message
        self.execution_id = execution_id


class QueryConfigurationError(QueryServiceError):
    """Raised when restricted query execution credentials are missing or invalid."""


class QueryPermissionError(QueryServiceError):
    """Raised when PostgreSQL rejects a query due to permissions or read-only rules."""


class QueryTimeoutError(QueryServiceError):
    """Raised when a query exceeds PostgreSQL statement_timeout."""


class QueryExecutionError(QueryServiceError):
    """Raised when query execution fails due to SQL errors or DB unavailability."""


class QueryNotFoundError(Exception):
    """Raised when a requested query execution record does not exist."""


def serialize_value(value: Any) -> Any:
    """Safely convert PostgreSQL / Python values into JSON-compatible representations."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    if isinstance(value, Decimal):
        # Preserve exact numeric precision as string
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {str(k): serialize_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [serialize_value(item) for item in value]
    return str(value)


class RestrictedQueryEnginePool:
    """
    Manages bounded, read-only SQLAlchemy engines strictly for Phase 5 query execution.
    Never uses the application/migration owner engine.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._managed_init_lock = threading.Lock()
        self._external_init_locks: dict[uuid.UUID, threading.Lock] = {}
        self._external_generations: dict[uuid.UUID, int] = {}
        self._external_epoch: int = 0
        self._managed_engine: tuple[str, Engine] | None = None
        self._external_engines: dict[uuid.UUID, tuple[str, Engine]] = {}

    def _get_external_init_lock(self, connection_id: uuid.UUID) -> threading.Lock:
        with self._lock:
            lock = self._external_init_locks.get(connection_id)
            if lock is None:
                lock = threading.Lock()
                self._external_init_locks[connection_id] = lock
            return lock

    def _build_engine(self, url: Any) -> Engine:
        return create_engine(
            url,
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=3,
            pool_timeout=10,
            pool_recycle=1800,
            connect_args={
                "connect_timeout": settings.QUERY_CONNECTION_TIMEOUT_SECONDS,
                "options": "-c default_transaction_read_only=on",
            },
        )

    def get_managed_engine(self) -> Engine:
        raw_url = settings.QUERY_EXECUTION_DATABASE_URL
        if not raw_url or not raw_url.strip():
            raise QueryConfigurationError(
                "missing_execution_credentials",
                "Restricted managed query execution role is not configured (QUERY_EXECUTION_DATABASE_URL).",
            )
        sig = hashlib.sha256(raw_url.strip().encode("utf-8")).hexdigest()
        with self._lock:
            if self._managed_engine is not None:
                cached_sig, cached_eng = self._managed_engine
                if cached_sig == sig:
                    return cached_eng

        with self._managed_init_lock:
            with self._lock:
                if self._managed_engine is not None:
                    cached_sig, cached_eng = self._managed_engine
                    if cached_sig == sig:
                        return cached_eng

            try:
                parsed_url = make_url(raw_url.strip())
            except Exception as exc:
                raise QueryConfigurationError(
                    "invalid_execution_configuration",
                    "QUERY_EXECUTION_DATABASE_URL is not a valid database URL.",
                ) from exc

            new_eng = self._build_engine(parsed_url)
            old_eng: Engine | None = None
            with self._lock:
                if self._managed_engine is not None:
                    old_eng = self._managed_engine[1]
                self._managed_engine = (sig, new_eng)
            if old_eng is not None:
                old_eng.dispose()
            return new_eng

    def get_external_engine(self, conn: DatabaseConnection) -> Engine:
        if not conn.execution_username or not conn.encrypted_execution_password:
            raise QueryConfigurationError(
                "missing_execution_credentials",
                "External connection does not have restricted read-only execution credentials configured.",
            )

        sig_payload = "|".join(
            [
                conn.host,
                str(conn.port),
                conn.database_name,
                conn.execution_username,
                conn.encrypted_execution_password,
                conn.ssl_mode or "",
            ]
        )
        sig = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()

        with self._lock:
            cached = self._external_engines.get(conn.id)
            if cached is not None:
                cached_sig, cached_eng = cached
                if cached_sig == sig:
                    return cached_eng
            start_epoch = self._external_epoch
            start_gen = self._external_generations.get(conn.id, 0)
            init_lock = self._external_init_locks.get(conn.id)
            if init_lock is None:
                init_lock = threading.Lock()
                self._external_init_locks[conn.id] = init_lock

        with init_lock:
            with self._lock:
                if (
                    self._external_epoch != start_epoch
                    or self._external_generations.get(conn.id, 0) != start_gen
                ):
                    raise QueryConfigurationError(
                        "stale_execution_credentials",
                        "External connection credentials were invalidated while waiting for initialization.",
                    )
                cached = self._external_engines.get(conn.id)
                if cached is not None:
                    cached_sig, cached_eng = cached
                    if cached_sig == sig:
                        return cached_eng

            try:
                exec_pw = decrypt_secret(conn.encrypted_execution_password)
            except CryptoError as exc:
                raise QueryConfigurationError(
                    "credential_decryption_failed",
                    "Stored restricted execution credentials could not be decrypted.",
                ) from exc

            url = build_external_url(
                host=conn.host,
                port=conn.port,
                database_name=conn.database_name,
                username=conn.execution_username,
                password=exec_pw,
                ssl_mode=conn.ssl_mode,
            )
            new_eng = self._build_engine(url)
            old_eng: Engine | None = None
            stale = False
            with self._lock:
                current_epoch = self._external_epoch
                current_gen = self._external_generations.get(conn.id, 0)
                existing = self._external_engines.get(conn.id)
                if (
                    current_epoch != start_epoch
                    or current_gen != start_gen
                    or (existing is not None and existing[0] != sig)
                ):
                    stale = True
                else:
                    if existing is not None:
                        old_eng = existing[1]
                    self._external_engines[conn.id] = (sig, new_eng)
            if stale:
                new_eng.dispose()
                raise QueryConfigurationError(
                    "stale_execution_credentials",
                    "External connection credentials were invalidated during engine initialization.",
                )
            if old_eng is not None:
                old_eng.dispose()
            return new_eng

    def invalidate_external(self, connection_id: uuid.UUID) -> None:
        with self._lock:
            self._external_generations[connection_id] = (
                self._external_generations.get(connection_id, 0) + 1
            )
            cached = self._external_engines.pop(connection_id, None)
            self._external_init_locks.pop(connection_id, None)
        if cached is not None:
            cached[1].dispose()

    def dispose_all(self) -> None:
        with self._lock:
            managed = self._managed_engine
            self._managed_engine = None
            externals = list(self._external_engines.values())
            self._external_epoch += 1
            self._external_engines.clear()
            self._external_generations.clear()
            self._external_init_locks.clear()
        if managed is not None:
            managed[1].dispose()
        for _, eng in externals:
            eng.dispose()


query_engine_pool = RestrictedQueryEnginePool()


def _classify_query_error(exc: Exception) -> tuple[str, str, bool]:
    """
    Classify a psycopg / SQLAlchemy execution error into (category, safe_message, timed_out).
    Never exposes credentials, connection URLs, or internal stack traces.
    """
    orig = getattr(exc, "orig", exc)
    sqlstate = getattr(orig, "sqlstate", None)
    raw_msg = str(orig).lower()

    if sqlstate == "57014" or "statement timeout" in raw_msg or "canceling statement due to statement timeout" in raw_msg:
        return ("query_timeout", "Query exceeded the server statement timeout.", True)

    if sqlstate in ("42501", "25006") or "permission denied" in raw_msg or "read-only transaction" in raw_msg:
        return ("permission_denied", "Query rejected by database permissions or read-only transaction enforcement.", False)

    if sqlstate in ("42P01", "42703", "42601", "42883", "22P02", "22012", "22007"):
        return ("sql_execution_error", "SQL query failed during execution (check table/column names, syntax, or data types).", False)

    category, safe_msg = classify_driver_error(exc)
    return (category, safe_msg, category == "connection_timeout")


def _build_connection_snapshot(
    conn_model: DatabaseConnection | None,
    target_type: str,
) -> dict[str, Any]:
    if conn_model is not None:
        return {
            "connection_id": str(conn_model.id),
            "name": conn_model.name,
            "db_type": conn_model.db_type,
            "database_name": conn_model.database_name,
            "target_type": target_type,
        }
    return {
        "connection_id": None,
        "name": "DataPilot Managed Data (datapilot_data)",
        "db_type": "postgresql",
        "database_name": settings.DB_NAME or "datapilot",
        "target_type": "managed",
    }


class _ManagedTableRefCollector(Visitor):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[str] = []

    def visit_RangeVar(self, ancestors, node):
        schema_name = str(node.schemaname).lower() if getattr(node, "schemaname", None) else None
        rel_name = str(node.relname) if getattr(node, "relname", None) else ""
        if not rel_name:
            return
        if schema_name in (None, "datapilot_data") and rel_name not in self.tables:
            self.tables.append(rel_name)


def _resolve_dataset_provenance(db: Session, sql_text: str) -> list[dict[str, Any]]:
    try:
        stmts = parse_sql(sql_text)
    except ParseError:
        return []
    if not stmts:
        return []

    collector = _ManagedTableRefCollector()
    collector(stmts[0].stmt)
    if not collector.tables:
        return []

    imports = list(
        db.execute(
            select(DatasetImport)
            .where(
                DatasetImport.destination_schema == "datapilot_data",
                DatasetImport.destination_table.in_(collector.tables),
                DatasetImport.status == "succeeded",
            )
            .order_by(DatasetImport.created_at.desc())
        )
        .scalars()
        .all()
    )
    seen_tables: set[str] = set()
    provenance: list[dict[str, Any]] = []
    for imp in imports:
        if imp.destination_table in seen_tables:
            continue
        seen_tables.add(imp.destination_table)
        provenance.append(
            {
                "dataset_id": str(imp.dataset_id),
                "import_id": str(imp.id),
                "original_filename": imp.original_filename,
                "destination_schema": imp.destination_schema,
                "destination_table": imp.destination_table,
                "import_version": imp.import_version,
            }
        )
    return provenance


def _persist_query_execution(
    db: Session,
    *,
    connection_id: uuid.UUID | None,
    target_type: str,
    sql_text: str,
    status: str,
    started_at: datetime,
    completed_at: datetime,
    duration_ms: int,
    columns: list[dict[str, Any]],
    rows: list[list[Any]],
    row_count: int,
    truncated: bool,
    timed_out: bool,
    error_category: str | None = None,
    error_message: str | None = None,
    investigation_id: uuid.UUID | None = None,
    parent_execution_id: uuid.UUID | None = None,
    natural_language_query_id: uuid.UUID | None = None,
    query_source: str = "manual",
    original_question: str | None = None,
    generated_sql: str | None = None,
    executed_sql: str | None = None,
    had_parameters: bool = False,
    parameter_count: int = 0,
    connection_snapshot_json: dict[str, Any] | None = None,
    schema_fingerprint: str | None = None,
    schema_snapshot_note: str | None = None,
    dataset_provenance_json: list[dict[str, Any]] | None = None,
    result_size_bytes: int | None = None,
    owner_id: uuid.UUID | None = None,
) -> QueryExecution:
    record = QueryExecution(
        owner_id=owner_id,
        connection_id=connection_id,
        target_type=target_type,
        sql_text=sql_text,
        status=status,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        columns=columns,
        rows=rows,
        row_count=row_count,
        truncated=truncated,
        timed_out=timed_out,
        error_category=error_category,
        error_message=error_message,
        investigation_id=investigation_id,
        parent_execution_id=parent_execution_id,
        natural_language_query_id=natural_language_query_id,
        query_source=query_source,
        original_question=original_question,
        generated_sql=generated_sql,
        executed_sql=executed_sql,
        had_parameters=had_parameters,
        parameter_count=parameter_count,
        connection_snapshot_json=connection_snapshot_json,
        schema_fingerprint=schema_fingerprint,
        schema_snapshot_note=schema_snapshot_note,
        dataset_provenance_json=dataset_provenance_json,
        result_size_bytes=result_size_bytes,
    )
    try:
        db.add(record)
        db.commit()
        db.refresh(record)
        return record
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Failed to persist query execution metadata")
        raise


def execute_query(
    db: Session,
    *,
    sql_text: str,
    connection_id: uuid.UUID | None = None,
    parameters: list[Any] | None = None,
    investigation_id: uuid.UUID | None = None,
    parent_execution_id: uuid.UUID | None = None,
    natural_language_query_id: uuid.UUID | None = None,
    query_source: str = "manual",
    original_question: str | None = None,
    generated_sql: str | None = None,
    owner_id: uuid.UUID | None = None,
) -> QueryExecution:
    """
    Validate and execute a read-only SQL query against either the managed datapilot_data
    role or a registered external connection's restricted execution role.

    Reported duration_ms covers database execution and bounded result fetching.
    """
    started_at = datetime.now(timezone.utc)
    target_type = "external" if connection_id is not None else "managed"

    # 1. Resolve target connection & investigation first
    conn_model: DatabaseConnection | None = None
    if connection_id is not None:
        conn_model = get_connection(db, connection_id, owner_id=owner_id)

    if investigation_id is not None:
        inv = db.get(Investigation, investigation_id)
        if inv is None or (owner_id is not None and inv.owner_id != owner_id):
            raise QueryConfigurationError("invalid_investigation", "Investigation not found.")

    conn_snapshot = _build_connection_snapshot(conn_model, target_type)
    schema_fp = conn_model.schema_fingerprint if conn_model is not None else None
    schema_note = (
        "Schema fingerprint identifies the discovered schema version at execution time; "
        "full historical DDL is not stored."
        if schema_fp
        else None
    )
    dataset_prov = _resolve_dataset_provenance(db, sql_text) if target_type == "managed" else []
    had_params = bool(parameters)
    param_cnt = len(parameters) if parameters else 0
    provenance_kwargs: dict[str, Any] = {
        "investigation_id": investigation_id,
        "parent_execution_id": parent_execution_id,
        "natural_language_query_id": natural_language_query_id,
        "query_source": query_source,
        "original_question": original_question,
        "generated_sql": generated_sql,
        "had_parameters": had_params,
        "parameter_count": param_cnt,
        "connection_snapshot_json": conn_snapshot,
        "schema_fingerprint": schema_fp,
        "schema_snapshot_note": schema_note,
        "owner_id": owner_id,
        "dataset_provenance_json": dataset_prov or None,
    }

    # 2. Structural AST & parameter validation
    try:
        validated = validate_read_only_sql(sql_text, parameters=parameters)
        exec_sql, exec_params = prepare_psycopg_parameters(
            validated.sql, validated.param_refs, parameters
        )
    except SQLValidationError as exc:
        completed_at = datetime.now(timezone.utc)
        record = _persist_query_execution(
            db,
            connection_id=connection_id,
            target_type=target_type,
            sql_text=sql_text[: settings.QUERY_MAX_SQL_LENGTH],
            status="failed",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=0,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            timed_out=False,
            error_category=exc.category,
            error_message=exc.message,
            executed_sql=sql_text[: settings.QUERY_MAX_SQL_LENGTH],
            result_size_bytes=0,
            **provenance_kwargs,
        )
        logger.info(
            "Query validation rejected execution_id=%s connection_id=%s target=%s category=%s",
            record.id,
            connection_id,
            target_type,
            exc.category,
        )
        raise SQLValidationError(exc.category, exc.message) from exc

    # 3. Resolve restricted execution engine
    try:
        if conn_model is not None:
            target_engine = query_engine_pool.get_external_engine(conn_model)
        else:
            target_engine = query_engine_pool.get_managed_engine()
    except QueryConfigurationError as exc:
        completed_at = datetime.now(timezone.utc)
        record = _persist_query_execution(
            db,
            connection_id=connection_id,
            target_type=target_type,
            sql_text=validated.sql,
            status="failed",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=0,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            timed_out=False,
            error_category=exc.category,
            error_message=exc.message,
            executed_sql=validated.sql,
            result_size_bytes=0,
            **provenance_kwargs,
        )
        raise QueryConfigurationError(exc.category, exc.message, execution_id=record.id) from exc

    # 4. Execute inside read-only transaction with statement_timeout and bounded fetch
    max_rows = settings.QUERY_MAX_ROWS
    max_result_bytes = settings.QUERY_MAX_RESULT_BYTES
    timeout_ms = settings.QUERY_TIMEOUT_SECONDS * 1000
    t0 = time_mod.monotonic()

    try:
        total_bytes = 0
        with target_engine.connect() as ext_conn:
            try:
                ext_conn.execute(text("SET TRANSACTION READ ONLY"))
                ext_conn.execute(text(f"SET LOCAL statement_timeout = {int(timeout_ms)}"))

                raw_conn = ext_conn.connection.driver_connection
                cursor_name = f"dp_q_{uuid.uuid4().hex[:12]}"
                with raw_conn.cursor(name=cursor_name) as cur:
                    if exec_params:
                        cur.execute(exec_sql, exec_params)
                    else:
                        cur.execute(exec_sql)

                    columns_meta: list[dict[str, Any]] = []
                    if cur.description:
                        type_registry = getattr(raw_conn.adapters, "types", None)
                        for col in cur.description:
                            type_name = None
                            if type_registry is not None and col.type_code is not None:
                                type_info = type_registry.get(col.type_code)
                                if type_info is not None:
                                    type_name = type_info.name
                            columns_meta.append(
                                {"name": col.name, "data_type": type_name}
                            )

                    bounded_rows: list[list[Any]] = []
                    truncated = False
                    if cur.description is not None:
                        total_bytes = len(
                            json.dumps(columns_meta, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                        ) + 2
                        batch_size = min(100, max_rows + 1)
                        while not truncated:
                            batch = cur.fetchmany(batch_size)
                            if not batch:
                                break
                            for row in batch:
                                if len(bounded_rows) >= max_rows:
                                    truncated = True
                                    break
                                serialized_row = [serialize_value(cell) for cell in row]
                                row_bytes = len(
                                    json.dumps(
                                        serialized_row,
                                        separators=(",", ":"),
                                        ensure_ascii=False,
                                    ).encode("utf-8")
                                ) + (1 if bounded_rows else 0)
                                if total_bytes + row_bytes > max_result_bytes:
                                    truncated = True
                                    break
                                bounded_rows.append(serialized_row)
                                total_bytes += row_bytes
            finally:
                ext_conn.rollback()

        duration_ms = max(0, int((time_mod.monotonic() - t0) * 1000))
        completed_at = datetime.now(timezone.utc)
        record = _persist_query_execution(
            db,
            connection_id=connection_id,
            target_type=target_type,
            sql_text=validated.sql,
            status="completed",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            columns=columns_meta,
            rows=bounded_rows,
            row_count=len(bounded_rows),
            truncated=truncated,
            timed_out=False,
            executed_sql=validated.sql,
            result_size_bytes=total_bytes,
            **provenance_kwargs,
        )
        logger.info(
            "Query executed execution_id=%s connection_id=%s target=%s status=completed rows=%s truncated=%s duration_ms=%s",
            record.id,
            connection_id,
            target_type,
            record.row_count,
            record.truncated,
            record.duration_ms,
        )
        return record

    except (PsycopgError, SQLAlchemyError) as exc:
        duration_ms = max(0, int((time_mod.monotonic() - t0) * 1000))
        completed_at = datetime.now(timezone.utc)
        category, safe_msg, timed_out = _classify_query_error(exc)

        record = _persist_query_execution(
            db,
            connection_id=connection_id,
            target_type=target_type,
            sql_text=validated.sql,
            status="failed",
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
            columns=[],
            rows=[],
            row_count=0,
            truncated=False,
            timed_out=timed_out,
            error_category=category,
            error_message=safe_msg,
            executed_sql=validated.sql,
            result_size_bytes=0,
            **provenance_kwargs,
        )
        logger.warning(
            "Query execution failed execution_id=%s connection_id=%s target=%s category=%s timed_out=%s duration_ms=%s",
            record.id,
            connection_id,
            target_type,
            category,
            timed_out,
            duration_ms,
        )
        if timed_out:
            raise QueryTimeoutError(category, safe_msg, execution_id=record.id) from exc
        if category == "permission_denied":
            raise QueryPermissionError(category, safe_msg, execution_id=record.id) from exc
        raise QueryExecutionError(category, safe_msg, execution_id=record.id) from exc


def get_query_execution(
    db: Session, query_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> QueryExecution:
    """Retrieve a single query execution record by ID."""
    try:
        record = db.get(QueryExecution, query_id)
    except SQLAlchemyError as exc:
        raise QueryExecutionError("database_error", "Failed to retrieve query execution.") from exc

    if record is None or (owner_id is not None and record.owner_id != owner_id):
        raise QueryNotFoundError("Query execution not found.")
    return record


def list_query_history(
    db: Session,
    *,
    connection_id: uuid.UUID | None = None,
    investigation_id: uuid.UUID | None = None,
    status: str | None = None,
    query_source: str | None = None,
    dataset_id: uuid.UUID | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    limit: int = 20,
    offset: int = 0,
    owner_id: uuid.UUID | None = None,
) -> tuple[list[QueryExecution], int]:
    """List lightweight query execution history with filtering, ordering, and pagination."""
    try:
        base_filter = []
        if owner_id is not None:
            base_filter.append(QueryExecution.owner_id == owner_id)
        if connection_id is not None:
            base_filter.append(QueryExecution.connection_id == connection_id)
        if investigation_id is not None:
            base_filter.append(QueryExecution.investigation_id == investigation_id)
        if status is not None:
            base_filter.append(QueryExecution.status == status)
        if query_source is not None:
            base_filter.append(QueryExecution.query_source == query_source)
        if dataset_id is not None:
            base_filter.append(
                QueryExecution.dataset_provenance_json.is_not(None)
            )
            base_filter.append(
                cast(QueryExecution.dataset_provenance_json, Text).contains(str(dataset_id))
            )
        if start_date is not None:
            base_filter.append(QueryExecution.created_at >= start_date)
        if end_date is not None:
            base_filter.append(QueryExecution.created_at <= end_date)

        total = int(
            db.execute(
                select(func.count(QueryExecution.id)).where(*base_filter)
            ).scalar_one()
        )
        items = list(
            db.execute(
                select(QueryExecution)
                .options(
                    load_only(
                        QueryExecution.id,
                        QueryExecution.connection_id,
                        QueryExecution.target_type,
                        QueryExecution.sql_text,
                        QueryExecution.status,
                        QueryExecution.row_count,
                        QueryExecution.truncated,
                        QueryExecution.timed_out,
                        QueryExecution.duration_ms,
                        QueryExecution.started_at,
                        QueryExecution.completed_at,
                        QueryExecution.error_category,
                        QueryExecution.error_message,
                        QueryExecution.investigation_id,
                        QueryExecution.parent_execution_id,
                        QueryExecution.natural_language_query_id,
                        QueryExecution.query_source,
                        QueryExecution.original_question,
                        QueryExecution.had_parameters,
                        QueryExecution.connection_snapshot_json,
                        QueryExecution.schema_fingerprint,
                        QueryExecution.created_at,
                    )
                )
                .where(*base_filter)
                .order_by(QueryExecution.created_at.desc(), QueryExecution.id.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return items, total
    except SQLAlchemyError as exc:
        raise QueryExecutionError("database_error", "Failed to retrieve query history.") from exc


def evaluate_rerun_eligibility(db: Session, record: QueryExecution) -> RerunEligibility:
    """Assess whether a historical QueryExecution can currently be safely rerun."""
    connection_available = True
    schema_changed: bool | None = None
    if record.target_type == "external":
        if record.connection_id is None:
            connection_available = False
        else:
            live_conn = db.get(DatabaseConnection, record.connection_id)
            if live_conn is None:
                connection_available = False
            elif record.schema_fingerprint and live_conn.schema_fingerprint:
                schema_changed = live_conn.schema_fingerprint != record.schema_fingerprint

    if not connection_available:
        return RerunEligibility(
            eligible=False,
            reason="Original database connection is no longer available.",
            requires_parameters=bool(record.had_parameters),
            connection_available=False,
            schema_changed=schema_changed,
        )

    if record.error_category in (
        "empty_sql",
        "sql_syntax_error",
        "unsupported_sql",
        "blocked_function",
        "multiple_statements",
        "sql_too_long",
    ):
        return RerunEligibility(
            eligible=False,
            reason=f"Query failed SQL validation ({record.error_category}) and cannot be rerun.",
            requires_parameters=bool(record.had_parameters),
            connection_available=True,
            schema_changed=schema_changed,
        )

    reason = (
        "Explicit parameter values must be supplied to rerun this parameterized query."
        if record.had_parameters
        else None
    )
    return RerunEligibility(
        eligible=True,
        reason=reason,
        requires_parameters=bool(record.had_parameters),
        connection_available=True,
        schema_changed=schema_changed,
    )


def build_reopen_response(db: Session, record: QueryExecution) -> QueryExecutionResponse:
    """Serialize a QueryExecution with provenance metadata, snapshot notes, and rerun eligibility."""
    resp = QueryExecutionResponse.model_validate(record)
    if record.executed_sql is None:
        resp.executed_sql = record.sql_text
    if record.truncated:
        resp.result_snapshot_note = (
            "Stored result snapshot is bounded by server row/byte limits and does not contain "
            "the full database result. Rerun to execute again."
        )
    resp.rerun_eligibility = evaluate_rerun_eligibility(db, record)
    if record.status == "completed":
        resp.visualization = build_visualization(
            record.columns or [],
            record.rows or [],
            query_execution_id=record.id,
            title_hint=record.original_question,
            result_truncated=bool(record.truncated),
        )
    else:
        resp.visualization = None
    return resp


def rerun_query_execution(
    db: Session,
    query_id: uuid.UUID,
    *,
    parameters: list[Any] | None = None,
    investigation_id: uuid.UUID | None = None,
    owner_id: uuid.UUID | None = None,
) -> QueryExecution:
    """
    Safely rerun an eligible historical QueryExecution:
    - Verifies original execution and live connection availability
    - Requires explicit parameters when the original query was parameterized
    - Revalidates SQL through Phase 5 AST (and Phase 7 schema validation when metadata exists)
    - Executes through Phase 5 restricted execution, creating a new linked QueryExecution
    - Never modifies the original QueryExecution record
    """
    original = get_query_execution(db, query_id, owner_id=owner_id)
    eligibility = evaluate_rerun_eligibility(db, original)
    if not eligibility.connection_available:
        raise QueryConfigurationError(
            "connection_unavailable",
            eligibility.reason or "Original database connection is no longer available.",
        )
    if not eligibility.eligible:
        raise QueryConfigurationError(
            "rerun_ineligible",
            eligibility.reason or "This query execution is not eligible for rerun.",
        )
    if original.had_parameters and parameters is None:
        raise QueryConfigurationError(
            "parameters_required",
            "This parameterized query requires explicit parameter values to rerun.",
        )

    sql_to_run = original.executed_sql or original.sql_text
    validate_read_only_sql(sql_to_run, parameters=parameters)

    if original.connection_id is not None:
        has_discovered = (
            db.execute(
                select(func.count(DiscoveredTable.id)).where(
                    DiscoveredTable.connection_id == original.connection_id
                )
            ).scalar_one()
            > 0
        )
        if has_discovered:
            validate_generated_sql_against_schema(
                db,
                original.connection_id,
                sql_to_run,
                parameters=parameters,
            )

    target_inv_id = (
        investigation_id if investigation_id is not None else original.investigation_id
    )
    return execute_query(
        db,
        sql_text=sql_to_run,
        connection_id=original.connection_id,
        parameters=parameters,
        investigation_id=target_inv_id,
        parent_execution_id=original.id,
        natural_language_query_id=original.natural_language_query_id,
        query_source="rerun",
        original_question=original.original_question,
        generated_sql=original.generated_sql,
        owner_id=owner_id if owner_id is not None else original.owner_id,
    )
