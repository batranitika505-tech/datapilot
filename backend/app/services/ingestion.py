import csv
from datetime import datetime, timezone
import io
import logging
from pathlib import Path
from typing import Sequence
import uuid

from psycopg import Error as PsycopgError
from psycopg import sql
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.dataset import Dataset
from app.models.dataset_import import DatasetImport
from app.schemas.dataset_import import (
    ALLOWED_IMPORT_POSTGRES_TYPES,
    ColumnOverride,
    ImportColumnPreview,
    ImportPreviewResponse,
)
from app.services.dataset import PROJECT_ROOT
from app.services.type_inference import (
    InferredCSVSchema,
    infer_csv_schema_from_path,
    normalize_column_name,
    normalize_custom_table_name,
    normalize_table_base_name,
)

logger = logging.getLogger(__name__)

MANAGED_DATA_SCHEMA = "datapilot_data"


class IngestionError(Exception):
    """Base exception for CSV ingestion service."""


class IngestionDatasetNotFoundError(IngestionError):
    """Raised when the source dataset or import record does not exist."""


class IngestionFileNotFoundError(IngestionError):
    """Raised when the original uploaded CSV file is missing on disk."""


class IngestionValidationError(IngestionError):
    """Raised when CSV structure, overrides, or post-import validation fails."""


class IngestionConflictError(IngestionError):
    """Raised when the destination table already exists in datapilot_data."""


class IngestionExecutionError(IngestionError):
    """Raised when PostgreSQL table creation, COPY loading, or lineage persistence fails."""


def resolve_dataset_csv_path(dataset: Dataset, project_root: Path | None = None) -> Path:
    """Resolve a dataset's stored relative or external absolute path safely."""
    stored = Path(dataset.storage_path)
    if stored.is_absolute():
        return stored
    root = project_root if project_root is not None else PROJECT_ROOT
    return (root / stored).resolve()


def _get_dataset_or_raise(db: Session, dataset_id: uuid.UUID, for_update: bool = False) -> Dataset:
    statement = select(Dataset).where(Dataset.id == dataset_id)
    if for_update:
        statement = statement.with_for_update()
    dataset = db.execute(statement).scalar_one_or_none()
    if dataset is None:
        raise IngestionDatasetNotFoundError("Dataset not found.")
    return dataset


def _get_next_import_version(db: Session, dataset_id: uuid.UUID) -> int:
    max_version = db.execute(
        select(func.max(DatasetImport.import_version)).where(
            DatasetImport.dataset_id == dataset_id,
            DatasetImport.status == "succeeded",
        )
    ).scalar()
    return int(max_version or 0) + 1


def _apply_overrides(
    inferred: InferredCSVSchema,
    overrides: Sequence[ColumnOverride] | None,
) -> list[dict]:
    """
    Validate and merge user-supplied column overrides with inferred schema.
    Returns ordered list of column specs:
      {original_name, normalized_name, ordinal_position, inferred_type, selected_type, nullable, sample_values, warnings, name_transformed}
    """
    override_map: dict[str, ColumnOverride] = {}
    if overrides:
        known_originals = {c.original_name for c in inferred.columns}
        for ov in overrides:
            if ov.original_name not in known_originals:
                raise IngestionValidationError(
                    f"Override references unknown CSV column '{ov.original_name}'."
                )
            if ov.original_name in override_map:
                raise IngestionValidationError(
                    f"Duplicate override for column '{ov.original_name}'."
                )
            override_map[ov.original_name] = ov

    resolved_specs: list[dict] = []
    used_normalized_names: set[str] = set()

    for col in inferred.columns:
        ov = override_map.get(col.original_name)
        norm_name = col.normalized_name
        selected_type = col.inferred_type
        warnings = list(col.warnings)

        if ov is not None:
            if ov.normalized_name is not None:
                norm_name = normalize_column_name(ov.normalized_name, col.ordinal_position)
            if ov.data_type is not None:
                upper_type = " ".join(ov.data_type.strip().upper().split())
                if upper_type not in ALLOWED_IMPORT_POSTGRES_TYPES:
                    raise IngestionValidationError(
                        f"Unsupported PostgreSQL type override '{ov.data_type}'."
                    )
                selected_type = upper_type

        if norm_name in used_normalized_names:
            raise IngestionValidationError(
                f"Duplicate target PostgreSQL column name '{norm_name}'."
            )
        used_normalized_names.add(norm_name)

        resolved_specs.append(
            {
                "original_name": col.original_name,
                "normalized_name": norm_name,
                "ordinal_position": col.ordinal_position,
                "inferred_type": col.inferred_type,
                "selected_type": selected_type,
                "nullable": col.nullable,
                "sample_values": col.sample_values,
                "warnings": warnings,
                "name_transformed": col.original_name != norm_name,
            }
        )

    return resolved_specs


def _resolve_destination_table(
    dataset: Dataset,
    next_version: int,
    table_name: str | None = None,
) -> str:
    if table_name is not None:
        try:
            return normalize_custom_table_name(table_name)
        except ValueError as exc:
            raise IngestionValidationError(str(exc)) from exc
    base = normalize_table_base_name(dataset.filename)
    return f"{base}_v{next_version}"


def _table_exists_in_managed_schema(db: Session, table_name: str) -> bool:
    regclass = db.execute(
        text(
            """
            SELECT 1
            FROM pg_catalog.pg_class c
            JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = :schema_name AND c.relname = :table_name
            """
        ),
        {"schema_name": MANAGED_DATA_SCHEMA, "table_name": table_name},
    ).scalar()
    return regclass is not None


def _pg_type_matches(confirmed_type: str, actual_format_type: str) -> bool:
    """Compare confirmed DDL type against PostgreSQL format_type(atttypid, atttypmod)."""
    expected_map = {
        "TEXT": "text",
        "INTEGER": "integer",
        "BIGINT": "bigint",
        "NUMERIC": "numeric",
        "DOUBLE PRECISION": "double precision",
        "BOOLEAN": "boolean",
        "DATE": "date",
        "TIMESTAMP": "timestamp without time zone",
        "TIMESTAMPTZ": "timestamp with time zone",
        "UUID": "uuid",
    }
    return actual_format_type == expected_map.get(confirmed_type, confirmed_type.lower())


def preview_dataset_import(
    db: Session,
    dataset_id: uuid.UUID,
    table_name: str | None = None,
    column_overrides: Sequence[ColumnOverride] | None = None,
    project_root: Path | None = None,
) -> ImportPreviewResponse:
    """Inspect an uploaded dataset's CSV on disk and return an inferred relational schema preview."""
    dataset = _get_dataset_or_raise(db, dataset_id)
    csv_path = resolve_dataset_csv_path(dataset, project_root=project_root)
    if not csv_path.exists() or not csv_path.is_file():
        raise IngestionFileNotFoundError("Original dataset CSV file is missing from storage.")

    try:
        inferred = infer_csv_schema_from_path(csv_path)
    except ValueError as exc:
        raise IngestionValidationError(str(exc)) from exc

    next_version = _get_next_import_version(db, dataset_id)
    proposed_table = _resolve_destination_table(dataset, next_version, table_name=table_name)
    resolved_specs = _apply_overrides(inferred, column_overrides)

    top_warnings: list[str] = []
    if _table_exists_in_managed_schema(db, proposed_table):
        top_warnings.append(
            f"Destination table '{MANAGED_DATA_SCHEMA}.{proposed_table}' already exists."
        )

    return ImportPreviewResponse(
        dataset_id=dataset.id,
        original_filename=dataset.filename,
        destination_schema=MANAGED_DATA_SCHEMA,
        proposed_table_name=proposed_table,
        next_version=next_version,
        total_rows=inferred.total_rows,
        total_columns=inferred.total_columns,
        columns=[ImportColumnPreview(**spec) for spec in resolved_specs],
        warnings=top_warnings,
    )


def _record_failed_import(
    db: Session,
    *,
    dataset: Dataset,
    destination_database: str,
    destination_table: str,
    import_config: dict,
    column_mapping: dict,
    inferred_types: dict,
    confirmed_types: dict,
    source_row_count: int | None,
    started_at: datetime,
    failure_category: str,
    failure_message: str,
) -> None:
    """Persist a failed DatasetImport lineage record in a clean transaction after rollback."""
    completed_at = datetime.now(timezone.utc)
    duration_ms = max(0, int((completed_at - started_at).total_seconds() * 1000))
    failed_record = DatasetImport(
        dataset_id=dataset.id,
        original_filename=dataset.filename,
        destination_database=destination_database,
        destination_schema=MANAGED_DATA_SCHEMA,
        destination_table=destination_table,
        status="failed",
        import_version=None,
        import_config=import_config,
        column_mapping=column_mapping,
        inferred_types=inferred_types,
        confirmed_types=confirmed_types,
        source_row_count=source_row_count,
        imported_row_count=0,
        imported_column_count=0,
        started_at=started_at,
        completed_at=completed_at,
        duration_ms=duration_ms,
        failure_category=failure_category,
        failure_message=failure_message,
    )
    try:
        db.add(failed_record)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Failed to record failed import metadata for dataset_id=%s", dataset.id)


def execute_dataset_import(
    db: Session,
    dataset_id: uuid.UUID,
    table_name: str | None = None,
    column_overrides: Sequence[ColumnOverride] | None = None,
    project_root: Path | None = None,
) -> DatasetImport:
    """
    Create a managed PostgreSQL table in 'datapilot_data', stream CSV rows via COPY FROM STDIN,
    validate imported row count and column types, and persist DatasetImport lineage atomically.
    """
    started_at = datetime.now(timezone.utc)
    # Lock dataset row to serialize concurrent imports and version assignment
    dataset = _get_dataset_or_raise(db, dataset_id, for_update=True)
    csv_path = resolve_dataset_csv_path(dataset, project_root=project_root)
    if not csv_path.exists() or not csv_path.is_file():
        raise IngestionFileNotFoundError("Original dataset CSV file is missing from storage.")

    db_name = str(db.execute(text("SELECT current_database()")).scalar_one())

    try:
        inferred = infer_csv_schema_from_path(csv_path)
    except ValueError as exc:
        raise IngestionValidationError(str(exc)) from exc

    next_version = _get_next_import_version(db, dataset_id)
    destination_table = _resolve_destination_table(dataset, next_version, table_name=table_name)
    resolved_specs = _apply_overrides(inferred, column_overrides)

    if _table_exists_in_managed_schema(db, destination_table):
        raise IngestionConflictError(
            f"Destination table '{MANAGED_DATA_SCHEMA}.{destination_table}' already exists."
        )

    column_mapping = {s["original_name"]: s["normalized_name"] for s in resolved_specs}
    inferred_types = {s["normalized_name"]: s["inferred_type"] for s in resolved_specs}
    confirmed_types = {s["normalized_name"]: s["selected_type"] for s in resolved_specs}
    import_config = {
        "table_name": destination_table,
        "column_overrides": [ov.model_dump() for ov in (column_overrides or [])],
    }

    try:
        # Resolve administrator-provisioned managed schema and its owner (never create it here)
        schema_row = db.execute(
            text(
                """
                SELECT r.rolname AS schema_owner, current_user AS cur_user
                FROM pg_namespace n
                JOIN pg_roles r ON r.oid = n.nspowner
                WHERE n.nspname = :schema_name
                """
            ),
            {"schema_name": MANAGED_DATA_SCHEMA},
        ).mappings().first()

        if schema_row is None:
            msg = (
                f"Managed data schema '{MANAGED_DATA_SCHEMA}' is not provisioned. "
                "Run database migrations and administrator provisioning before importing datasets."
            )
            db.rollback()
            _record_failed_import(
                db,
                dataset=dataset,
                destination_database=db_name,
                destination_table=destination_table,
                import_config=import_config,
                column_mapping=column_mapping,
                inferred_types=inferred_types,
                confirmed_types=confirmed_types,
                source_row_count=inferred.total_rows,
                started_at=started_at,
                failure_category="schema_not_provisioned",
                failure_message=msg,
            )
            raise IngestionExecutionError(msg)

        schema_owner = str(schema_row["schema_owner"])
        cur_user = str(schema_row["cur_user"])

        # Build safe parameterized/quoted CREATE TABLE DDL via psycopg.sql
        sa_conn = db.connection()
        raw_conn = sa_conn.connection.driver_connection

        col_defs = [
            sql.SQL("{} {}").format(
                sql.Identifier(spec["normalized_name"]),
                sql.SQL(spec["selected_type"]),
            )
            for spec in resolved_specs
        ]
        create_stmt = sql.SQL("CREATE TABLE {}.{} ({})").format(
            sql.Identifier(MANAGED_DATA_SCHEMA),
            sql.Identifier(destination_table),
            sql.SQL(", ").join(col_defs),
        )

        col_identifiers = [sql.Identifier(spec["normalized_name"]) for spec in resolved_specs]
        copy_stmt = sql.SQL("COPY {}.{} ({}) FROM STDIN WITH (FORMAT CSV, NULL '')").format(
            sql.Identifier(MANAGED_DATA_SCHEMA),
            sql.Identifier(destination_table),
            sql.SQL(", ").join(col_identifiers),
        )

        is_text_col = [spec["selected_type"] == "TEXT" for spec in resolved_specs]
        switched_role = False
        with raw_conn.cursor() as cur:
            if schema_owner and schema_owner != cur_user:
                cur.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(schema_owner)))
                switched_role = True

            cur.execute(create_stmt)

            with cur.copy(copy_stmt) as copy:
                line_buf = io.StringIO()
                csv_writer = csv.writer(line_buf, lineterminator="\n")
                with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
                    reader = csv.reader(f, strict=True)
                    next(reader)  # skip header row
                    for row in reader:
                        normalized_row = [
                            "" if cell.strip() == "" else (cell if is_txt else cell.strip())
                            for cell, is_txt in zip(row, is_text_col)
                        ]
                        line_buf.seek(0)
                        line_buf.truncate(0)
                        csv_writer.writerow(normalized_row)
                        copy.write(line_buf.getvalue())

            # Post-import row count validation inside the same transaction
            count_stmt = sql.SQL("SELECT COUNT(*) FROM {}.{}").format(
                sql.Identifier(MANAGED_DATA_SCHEMA),
                sql.Identifier(destination_table),
            )
            cur.execute(count_stmt)
            imported_row_count = int(cur.fetchone()[0])

            if switched_role:
                cur.execute("RESET ROLE")

        if imported_row_count != inferred.total_rows:
            raise IngestionValidationError(
                f"Row count mismatch after import: expected {inferred.total_rows}, got {imported_row_count}."
            )

        # Post-import column count and PostgreSQL type verification
        actual_cols = db.execute(
            text(
                """
                SELECT a.attname AS column_name, format_type(a.atttypid, a.atttypmod) AS pg_type
                FROM pg_catalog.pg_attribute a
                JOIN pg_catalog.pg_class c ON c.oid = a.attrelid
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = :schema_name
                  AND c.relname = :table_name
                  AND a.attnum > 0
                  AND NOT a.attisdropped
                ORDER BY a.attnum
                """
            ),
            {"schema_name": MANAGED_DATA_SCHEMA, "table_name": destination_table},
        ).mappings().all()

        if len(actual_cols) != len(resolved_specs):
            raise IngestionValidationError(
                f"Column count mismatch after import: expected {len(resolved_specs)}, got {len(actual_cols)}."
            )

        for spec, actual in zip(resolved_specs, actual_cols):
            if actual["column_name"] != spec["normalized_name"] or not _pg_type_matches(
                spec["selected_type"], actual["pg_type"]
            ):
                raise IngestionValidationError(
                    f"Column verification failed for '{spec['normalized_name']}'."
                )

        completed_at = datetime.now(timezone.utc)
        duration_ms = max(0, int((completed_at - started_at).total_seconds() * 1000))

        import_record = DatasetImport(
            dataset_id=dataset.id,
            original_filename=dataset.filename,
            destination_database=db_name,
            destination_schema=MANAGED_DATA_SCHEMA,
            destination_table=destination_table,
            status="succeeded",
            import_version=next_version,
            import_config=import_config,
            column_mapping=column_mapping,
            inferred_types=inferred_types,
            confirmed_types=confirmed_types,
            source_row_count=inferred.total_rows,
            imported_row_count=imported_row_count,
            imported_column_count=len(actual_cols),
            started_at=started_at,
            completed_at=completed_at,
            duration_ms=duration_ms,
        )
        db.add(import_record)
        db.commit()
        db.refresh(import_record)
        return import_record

    except IngestionValidationError as exc:
        db.rollback()
        _record_failed_import(
            db,
            dataset=dataset,
            destination_database=db_name,
            destination_table=destination_table,
            import_config=import_config,
            column_mapping=column_mapping,
            inferred_types=inferred_types,
            confirmed_types=confirmed_types,
            source_row_count=inferred.total_rows,
            started_at=started_at,
            failure_category="validation_failed",
            failure_message=str(exc),
        )
        raise

    except (csv.Error, UnicodeDecodeError) as exc:
        db.rollback()
        safe_msg = "Invalid CSV format or quoting"
        _record_failed_import(
            db,
            dataset=dataset,
            destination_database=db_name,
            destination_table=destination_table,
            import_config=import_config,
            column_mapping=column_mapping,
            inferred_types=inferred_types,
            confirmed_types=confirmed_types,
            source_row_count=inferred.total_rows,
            started_at=started_at,
            failure_category="validation_failed",
            failure_message=safe_msg,
        )
        raise IngestionValidationError(safe_msg) from exc

    except (PsycopgError, SQLAlchemyError) as exc:
        db.rollback()
        logger.warning(
            "CSV import failed for dataset_id=%s table=%s exc_type=%s",
            dataset_id,
            destination_table,
            type(exc).__name__,
        )
        safe_msg = "Failed to import CSV data into PostgreSQL (check column types and row formatting)."
        _record_failed_import(
            db,
            dataset=dataset,
            destination_database=db_name,
            destination_table=destination_table,
            import_config=import_config,
            column_mapping=column_mapping,
            inferred_types=inferred_types,
            confirmed_types=confirmed_types,
            source_row_count=inferred.total_rows,
            started_at=started_at,
            failure_category="database_import_failed",
            failure_message=safe_msg,
        )
        raise IngestionExecutionError(safe_msg) from exc


def list_dataset_imports(db: Session, dataset_id: uuid.UUID) -> Sequence[DatasetImport]:
    """List all import records for a dataset ordered by created_at descending."""
    _get_dataset_or_raise(db, dataset_id)
    try:
        statement = (
            select(DatasetImport)
            .where(DatasetImport.dataset_id == dataset_id)
            .order_by(DatasetImport.created_at.desc())
        )
        return db.execute(statement).scalars().all()
    except SQLAlchemyError as exc:
        raise IngestionExecutionError("Failed to retrieve dataset import history.") from exc


def get_dataset_import(
    db: Session,
    dataset_id: uuid.UUID,
    import_id: uuid.UUID,
) -> DatasetImport:
    """Retrieve a single import record belonging to dataset_id."""
    _get_dataset_or_raise(db, dataset_id)
    try:
        record = db.execute(
            select(DatasetImport).where(
                DatasetImport.id == import_id,
                DatasetImport.dataset_id == dataset_id,
            )
        ).scalar_one_or_none()
    except SQLAlchemyError as exc:
        raise IngestionExecutionError("Failed to retrieve dataset import details.") from exc

    if record is None:
        raise IngestionDatasetNotFoundError("Dataset import record not found.")
    return record
