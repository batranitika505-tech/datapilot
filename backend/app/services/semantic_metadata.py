from collections import defaultdict
import uuid

from pglast import ast, parse_sql
from pglast.parser import ParseError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models.schema_metadata import DiscoveredColumn, DiscoveredTable
from app.models.semantic import (
    SemanticBusinessRule,
    SemanticColumnMetadata,
    SemanticMetric,
    SemanticSynonym,
    SemanticTableMetadata,
    SemanticTerm,
)
from app.schemas.semantic import (
    BusinessRuleCreate,
    BusinessRuleResponse,
    BusinessRuleUpdate,
    ColumnSemanticResponse,
    ColumnSemanticUpsert,
    MetricCreate,
    MetricResponse,
    MetricUpdate,
    SynonymCreate,
    SynonymResponse,
    SynonymUpdate,
    TableSemanticResponse,
    TableSemanticUpsert,
    TermCreate,
    TermResponse,
    TermUpdate,
)
from app.services.connection import get_connection
from app.services.sql_validation import SQLValidationError, _SelectASTValidator


class SemanticServiceError(Exception):
    """Base exception for semantic metadata operations."""


class SemanticNotFoundError(SemanticServiceError):
    """Raised when a semantic record or referenced schema object does not exist."""


class SemanticConflictError(SemanticServiceError):
    """Raised when a duplicate semantic record or synonym is created."""


class SemanticValidationError(SemanticServiceError):
    """Raised when semantic metadata input or expression structure is invalid."""


def normalize_semantic_key(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _validate_table_exists(
    db: Session, connection_id: uuid.UUID, schema_name: str, table_name: str
) -> DiscoveredTable:
    table = db.execute(
        select(DiscoveredTable).where(
            DiscoveredTable.connection_id == connection_id,
            DiscoveredTable.schema_name == schema_name,
            DiscoveredTable.table_name == table_name,
        )
    ).scalar_one_or_none()
    if table is None:
        raise SemanticNotFoundError(
            f"Table '{schema_name}.{table_name}' does not exist in discovered schema metadata."
        )
    return table


def _validate_column_exists(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
) -> DiscoveredColumn:
    table = _validate_table_exists(db, connection_id, schema_name, table_name)
    col = db.execute(
        select(DiscoveredColumn).where(
            DiscoveredColumn.table_id == table.id,
            DiscoveredColumn.column_name == column_name,
        )
    ).scalar_one_or_none()
    if col is None:
        raise SemanticNotFoundError(
            f"Column '{schema_name}.{table_name}.{column_name}' does not exist in discovered schema metadata."
        )
    return col


def _validate_object_references(
    db: Session,
    connection_id: uuid.UUID,
    tables: list[str],
    columns: list[str],
) -> None:
    for tbl in tables:
        parts = tbl.split(".")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise SemanticValidationError(
                f"Invalid table reference '{tbl}'. Expected 'schema.table'."
            )
        _validate_table_exists(db, connection_id, parts[0], parts[1])

    for col in columns:
        parts = col.split(".")
        if len(parts) != 3 or not all(parts):
            raise SemanticValidationError(
                f"Invalid column reference '{col}'. Expected 'schema.table.column'."
            )
        _validate_column_exists(db, connection_id, parts[0], parts[1], parts[2])


def _validate_metric_ids(
    db: Session,
    connection_id: uuid.UUID,
    metric_ids: list[str],
) -> None:
    if not metric_ids:
        return
    parsed_ids: list[uuid.UUID] = []
    for raw_id in metric_ids:
        try:
            parsed_ids.append(uuid.UUID(str(raw_id)))
        except ValueError as exc:
            raise SemanticValidationError(f"Invalid metric UUID '{raw_id}'.") from exc

    found_ids = set(
        db.execute(
            select(SemanticMetric.id).where(
                SemanticMetric.connection_id == connection_id,
                SemanticMetric.id.in_(parsed_ids),
            )
        )
        .scalars()
        .all()
    )
    missing = [str(mid) for mid in parsed_ids if mid not in found_ids]
    if missing:
        raise SemanticNotFoundError(
            f"Referenced metric ID(s) not found for this connection: {', '.join(missing)}"
        )


def validate_metric_expression(expression: str) -> None:
    """
    Validate structural safety of a metric SQL expression using pglast AST parsing
    without executing anything against any database.
    """
    cleaned = expression.strip()
    if not cleaned:
        raise SemanticValidationError("Metric expression must not be empty.")
    try:
        stmts = parse_sql(f"SELECT {cleaned}")
    except ParseError as exc:
        raise SemanticValidationError(
            "Metric expression is not valid SQL expression syntax."
        ) from exc

    if len(stmts) != 1 or not isinstance(stmts[0].stmt, ast.SelectStmt):
        raise SemanticValidationError("Metric expression must be a single SQL expression.")
    try:
        _SelectASTValidator()(stmts[0].stmt)
    except SQLValidationError as exc:
        raise SemanticValidationError(exc.message) from exc


# ---------------------------------------------------------------------------
# Table & Column Semantic Descriptions
# ---------------------------------------------------------------------------


def _table_synonyms(
    db: Session, connection_id: uuid.UUID, schema_name: str, table_name: str
) -> list[SynonymResponse]:
    rows = list(
        db.execute(
            select(SemanticSynonym)
            .where(
                SemanticSynonym.connection_id == connection_id,
                SemanticSynonym.target_type == "table",
                SemanticSynonym.schema_name == schema_name,
                SemanticSynonym.table_name == table_name,
            )
            .order_by(SemanticSynonym.synonym.asc())
        )
        .scalars()
        .all()
    )
    return [SynonymResponse.model_validate(r) for r in rows]


def _column_synonyms(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
) -> list[SynonymResponse]:
    rows = list(
        db.execute(
            select(SemanticSynonym)
            .where(
                SemanticSynonym.connection_id == connection_id,
                SemanticSynonym.target_type == "column",
                SemanticSynonym.schema_name == schema_name,
                SemanticSynonym.table_name == table_name,
                SemanticSynonym.column_name == column_name,
            )
            .order_by(SemanticSynonym.synonym.asc())
        )
        .scalars()
        .all()
    )
    return [SynonymResponse.model_validate(r) for r in rows]


def upsert_table_semantic(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    payload: TableSemanticUpsert,
) -> TableSemanticResponse:
    get_connection(db, connection_id)
    _validate_table_exists(db, connection_id, schema_name, table_name)

    existing = db.execute(
        select(SemanticTableMetadata).where(
            SemanticTableMetadata.connection_id == connection_id,
            SemanticTableMetadata.schema_name == schema_name,
            SemanticTableMetadata.table_name == table_name,
        )
    ).scalar_one_or_none()

    if existing is None:
        record = SemanticTableMetadata(
            connection_id=connection_id,
            schema_name=schema_name,
            table_name=table_name,
            business_description=payload.business_description,
            source=payload.source,
            is_confirmed=payload.is_confirmed,
            is_stale=False,
        )
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.execute(
                select(SemanticTableMetadata).where(
                    SemanticTableMetadata.connection_id == connection_id,
                    SemanticTableMetadata.schema_name == schema_name,
                    SemanticTableMetadata.table_name == table_name,
                )
            ).scalar_one()
            if existing.is_confirmed and existing.source == "user_confirmed" and payload.source == "system_inferred":
                raise SemanticValidationError(
                    "System-inferred metadata cannot overwrite a user-confirmed table description."
                )
            if existing.business_description != payload.business_description:
                existing.previous_description = existing.business_description
            existing.business_description = payload.business_description
            existing.source = payload.source
            existing.is_confirmed = payload.is_confirmed
            existing.is_stale = False
            existing.stale_reason = None
            record = existing
            db.commit()
    else:
        if existing.is_confirmed and existing.source == "user_confirmed" and payload.source == "system_inferred":
            raise SemanticValidationError(
                "System-inferred metadata cannot overwrite a user-confirmed table description."
            )
        if existing.business_description != payload.business_description:
            existing.previous_description = existing.business_description
        existing.business_description = payload.business_description
        existing.source = payload.source
        existing.is_confirmed = payload.is_confirmed
        existing.is_stale = False
        existing.stale_reason = None
        record = existing
        db.commit()

    db.refresh(record)
    resp = TableSemanticResponse.model_validate(record)
    resp.synonyms = _table_synonyms(db, connection_id, schema_name, table_name)
    return resp


def get_table_semantic(
    db: Session, connection_id: uuid.UUID, schema_name: str, table_name: str
) -> TableSemanticResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticTableMetadata).where(
            SemanticTableMetadata.connection_id == connection_id,
            SemanticTableMetadata.schema_name == schema_name,
            SemanticTableMetadata.table_name == table_name,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError(
            f"Semantic metadata for table '{schema_name}.{table_name}' not found."
        )
    resp = TableSemanticResponse.model_validate(record)
    resp.synonyms = _table_synonyms(db, connection_id, schema_name, table_name)
    return resp


def delete_table_semantic(
    db: Session, connection_id: uuid.UUID, schema_name: str, table_name: str
) -> None:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticTableMetadata).where(
            SemanticTableMetadata.connection_id == connection_id,
            SemanticTableMetadata.schema_name == schema_name,
            SemanticTableMetadata.table_name == table_name,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError(
            f"Semantic metadata for table '{schema_name}.{table_name}' not found."
        )
    db.delete(record)
    db.commit()


def upsert_column_semantic(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
    payload: ColumnSemanticUpsert,
) -> ColumnSemanticResponse:
    get_connection(db, connection_id)
    _validate_column_exists(db, connection_id, schema_name, table_name, column_name)

    existing = db.execute(
        select(SemanticColumnMetadata).where(
            SemanticColumnMetadata.connection_id == connection_id,
            SemanticColumnMetadata.schema_name == schema_name,
            SemanticColumnMetadata.table_name == table_name,
            SemanticColumnMetadata.column_name == column_name,
        )
    ).scalar_one_or_none()

    if existing is None:
        record = SemanticColumnMetadata(
            connection_id=connection_id,
            schema_name=schema_name,
            table_name=table_name,
            column_name=column_name,
            business_description=payload.business_description,
            semantic_classification=payload.semantic_classification,
            unit_or_format=payload.unit_or_format,
            source=payload.source,
            is_confirmed=payload.is_confirmed,
            is_stale=False,
        )
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.execute(
                select(SemanticColumnMetadata).where(
                    SemanticColumnMetadata.connection_id == connection_id,
                    SemanticColumnMetadata.schema_name == schema_name,
                    SemanticColumnMetadata.table_name == table_name,
                    SemanticColumnMetadata.column_name == column_name,
                )
            ).scalar_one()
            if existing.is_confirmed and existing.source == "user_confirmed" and payload.source == "system_inferred":
                raise SemanticValidationError(
                    "System-inferred metadata cannot overwrite a user-confirmed column description."
                )
            if existing.business_description != payload.business_description:
                existing.previous_description = existing.business_description
            existing.business_description = payload.business_description
            existing.semantic_classification = payload.semantic_classification
            existing.unit_or_format = payload.unit_or_format
            existing.source = payload.source
            existing.is_confirmed = payload.is_confirmed
            existing.is_stale = False
            existing.stale_reason = None
            record = existing
            db.commit()
    else:
        if existing.is_confirmed and existing.source == "user_confirmed" and payload.source == "system_inferred":
            raise SemanticValidationError(
                "System-inferred metadata cannot overwrite a user-confirmed column description."
            )
        if existing.business_description != payload.business_description:
            existing.previous_description = existing.business_description
        existing.business_description = payload.business_description
        existing.semantic_classification = payload.semantic_classification
        existing.unit_or_format = payload.unit_or_format
        existing.source = payload.source
        existing.is_confirmed = payload.is_confirmed
        existing.is_stale = False
        existing.stale_reason = None
        record = existing
        db.commit()

    db.refresh(record)
    resp = ColumnSemanticResponse.model_validate(record)
    resp.synonyms = _column_synonyms(db, connection_id, schema_name, table_name, column_name)
    return resp


def get_column_semantic(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
) -> ColumnSemanticResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticColumnMetadata).where(
            SemanticColumnMetadata.connection_id == connection_id,
            SemanticColumnMetadata.schema_name == schema_name,
            SemanticColumnMetadata.table_name == table_name,
            SemanticColumnMetadata.column_name == column_name,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError(
            f"Semantic metadata for column '{schema_name}.{table_name}.{column_name}' not found."
        )
    resp = ColumnSemanticResponse.model_validate(record)
    resp.synonyms = _column_synonyms(db, connection_id, schema_name, table_name, column_name)
    return resp


def delete_column_semantic(
    db: Session,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
) -> None:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticColumnMetadata).where(
            SemanticColumnMetadata.connection_id == connection_id,
            SemanticColumnMetadata.schema_name == schema_name,
            SemanticColumnMetadata.table_name == table_name,
            SemanticColumnMetadata.column_name == column_name,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError(
            f"Semantic metadata for column '{schema_name}.{table_name}.{column_name}' not found."
        )
    db.delete(record)
    db.commit()


# ---------------------------------------------------------------------------
# Synonyms
# ---------------------------------------------------------------------------


def create_synonym(
    db: Session, connection_id: uuid.UUID, payload: SynonymCreate
) -> SynonymResponse:
    get_connection(db, connection_id)
    schema_name = payload.schema_name
    table_name = payload.table_name
    column_name = payload.column_name
    metric_id = payload.metric_id
    term_id = payload.term_id

    if payload.target_type == "table":
        _validate_table_exists(db, connection_id, schema_name, table_name)
        column_name = None
        metric_id = None
        term_id = None
    elif payload.target_type == "column":
        _validate_column_exists(db, connection_id, schema_name, table_name, column_name)
        metric_id = None
        term_id = None
    elif payload.target_type == "metric":
        metric = db.execute(
            select(SemanticMetric).where(
                SemanticMetric.id == metric_id,
                SemanticMetric.connection_id == connection_id,
            )
        ).scalar_one_or_none()
        if metric is None:
            raise SemanticNotFoundError("Referenced metric not found for this connection.")
        schema_name = table_name = column_name = None
        term_id = None
    elif payload.target_type == "term":
        term = db.execute(
            select(SemanticTerm).where(
                SemanticTerm.id == term_id,
                SemanticTerm.connection_id == connection_id,
            )
        ).scalar_one_or_none()
        if term is None:
            raise SemanticNotFoundError("Referenced term not found for this connection.")
        schema_name = table_name = column_name = None
        metric_id = None

    norm = normalize_semantic_key(payload.synonym)
    record = SemanticSynonym(
        connection_id=connection_id,
        target_type=payload.target_type,
        schema_name=schema_name,
        table_name=table_name,
        column_name=column_name,
        metric_id=metric_id,
        term_id=term_id,
        synonym=payload.synonym.strip(),
        normalized_synonym=norm,
        source=payload.source,
        is_confirmed=payload.is_confirmed,
        is_stale=False,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(
            f"Synonym '{payload.synonym}' already exists for this target."
        ) from exc
    db.refresh(record)
    return SynonymResponse.model_validate(record)


def list_synonyms(
    db: Session,
    connection_id: uuid.UUID,
    *,
    target_type: str | None = None,
    search: str | None = None,
) -> list[SynonymResponse]:
    get_connection(db, connection_id)
    stmt = select(SemanticSynonym).where(SemanticSynonym.connection_id == connection_id)
    if target_type:
        stmt = stmt.where(SemanticSynonym.target_type == target_type)
    if search:
        norm_q = normalize_semantic_key(search)
        stmt = stmt.where(SemanticSynonym.normalized_synonym.ilike(f"%{norm_q}%"))
    stmt = stmt.order_by(SemanticSynonym.synonym.asc())
    rows = list(db.execute(stmt).scalars().all())
    return [SynonymResponse.model_validate(r) for r in rows]


def update_synonym(
    db: Session,
    connection_id: uuid.UUID,
    synonym_id: uuid.UUID,
    payload: SynonymUpdate,
) -> SynonymResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticSynonym).where(
            SemanticSynonym.id == synonym_id,
            SemanticSynonym.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Synonym not found.")
    record.synonym = payload.synonym.strip()
    record.normalized_synonym = normalize_semantic_key(payload.synonym)
    if payload.is_confirmed is not None:
        record.is_confirmed = payload.is_confirmed
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(
            f"Synonym '{payload.synonym}' already exists for this target."
        ) from exc
    db.refresh(record)
    return SynonymResponse.model_validate(record)


def delete_synonym(
    db: Session, connection_id: uuid.UUID, synonym_id: uuid.UUID
) -> None:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticSynonym).where(
            SemanticSynonym.id == synonym_id,
            SemanticSynonym.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Synonym not found.")
    db.delete(record)
    db.commit()


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def _metric_synonyms(db: Session, connection_id: uuid.UUID, metric_id: uuid.UUID) -> list[SynonymResponse]:
    rows = list(
        db.execute(
            select(SemanticSynonym)
            .where(
                SemanticSynonym.connection_id == connection_id,
                SemanticSynonym.target_type == "metric",
                SemanticSynonym.metric_id == metric_id,
            )
            .order_by(SemanticSynonym.synonym.asc())
        )
        .scalars()
        .all()
    )
    return [SynonymResponse.model_validate(r) for r in rows]


def create_metric(
    db: Session, connection_id: uuid.UUID, payload: MetricCreate
) -> MetricResponse:
    get_connection(db, connection_id)
    validate_metric_expression(payload.expression)
    _validate_object_references(db, connection_id, payload.referenced_tables, payload.referenced_columns)

    norm_name = normalize_semantic_key(payload.name)
    record = SemanticMetric(
        connection_id=connection_id,
        name=payload.name.strip(),
        normalized_name=norm_name,
        description=payload.description.strip(),
        expression=payload.expression.strip(),
        referenced_tables=list(payload.referenced_tables),
        referenced_columns=list(payload.referenced_columns),
        result_data_type=payload.result_data_type,
        calculation_notes=payload.calculation_notes,
        is_active=payload.is_active,
        is_stale=False,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(f"Metric '{payload.name}' already exists.") from exc
    db.refresh(record)
    resp = MetricResponse.model_validate(record)
    resp.synonyms = []
    return resp


def list_metrics(
    db: Session, connection_id: uuid.UUID, *, active_only: bool = False
) -> list[MetricResponse]:
    get_connection(db, connection_id)
    stmt = select(SemanticMetric).where(SemanticMetric.connection_id == connection_id)
    if active_only:
        stmt = stmt.where(SemanticMetric.is_active.is_(True))
    stmt = stmt.order_by(SemanticMetric.name.asc())
    rows = list(db.execute(stmt).scalars().all())
    syn_map: dict[uuid.UUID, list[SynonymResponse]] = defaultdict(list)
    if rows:
        syns = list(
            db.execute(
                select(SemanticSynonym)
                .where(
                    SemanticSynonym.connection_id == connection_id,
                    SemanticSynonym.target_type == "metric",
                )
                .order_by(SemanticSynonym.synonym.asc())
            )
            .scalars()
            .all()
        )
        for s in syns:
            if s.metric_id:
                syn_map[s.metric_id].append(SynonymResponse.model_validate(s))
    result: list[MetricResponse] = []
    for r in rows:
        item = MetricResponse.model_validate(r)
        item.synonyms = syn_map.get(r.id, [])
        result.append(item)
    return result


def get_metric(db: Session, connection_id: uuid.UUID, metric_id: uuid.UUID) -> MetricResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticMetric).where(
            SemanticMetric.id == metric_id,
            SemanticMetric.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Metric not found.")
    resp = MetricResponse.model_validate(record)
    resp.synonyms = _metric_synonyms(db, connection_id, record.id)
    return resp


def update_metric(
    db: Session, connection_id: uuid.UUID, metric_id: uuid.UUID, payload: MetricUpdate
) -> MetricResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticMetric).where(
            SemanticMetric.id == metric_id,
            SemanticMetric.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Metric not found.")

    if payload.expression is not None:
        validate_metric_expression(payload.expression)
    ref_tables = payload.referenced_tables if payload.referenced_tables is not None else record.referenced_tables
    ref_cols = payload.referenced_columns if payload.referenced_columns is not None else record.referenced_columns
    _validate_object_references(db, connection_id, ref_tables, ref_cols)

    record.previous_definition = {
        "name": record.name,
        "description": record.description,
        "expression": record.expression,
        "referenced_tables": list(record.referenced_tables),
        "referenced_columns": list(record.referenced_columns),
    }

    if payload.name is not None:
        record.name = payload.name.strip()
        record.normalized_name = normalize_semantic_key(payload.name)
    if payload.description is not None:
        record.description = payload.description.strip()
    if payload.expression is not None:
        record.expression = payload.expression.strip()
    if payload.referenced_tables is not None:
        record.referenced_tables = list(payload.referenced_tables)
    if payload.referenced_columns is not None:
        record.referenced_columns = list(payload.referenced_columns)
    if payload.result_data_type is not None:
        record.result_data_type = payload.result_data_type
    if payload.calculation_notes is not None:
        record.calculation_notes = payload.calculation_notes
    if payload.is_active is not None:
        record.is_active = payload.is_active
    record.is_stale = False
    record.stale_reason = None

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(f"Metric '{record.name}' already exists.") from exc
    db.refresh(record)
    resp = MetricResponse.model_validate(record)
    resp.synonyms = _metric_synonyms(db, connection_id, record.id)
    return resp


def delete_metric(db: Session, connection_id: uuid.UUID, metric_id: uuid.UUID) -> None:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticMetric).where(
            SemanticMetric.id == metric_id,
            SemanticMetric.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Metric not found.")
    db.delete(record)
    db.commit()


# ---------------------------------------------------------------------------
# Business Terms
# ---------------------------------------------------------------------------


def _term_synonyms(db: Session, connection_id: uuid.UUID, term_id: uuid.UUID) -> list[SynonymResponse]:
    rows = list(
        db.execute(
            select(SemanticSynonym)
            .where(
                SemanticSynonym.connection_id == connection_id,
                SemanticSynonym.target_type == "term",
                SemanticSynonym.term_id == term_id,
            )
            .order_by(SemanticSynonym.synonym.asc())
        )
        .scalars()
        .all()
    )
    return [SynonymResponse.model_validate(r) for r in rows]


def create_term(db: Session, connection_id: uuid.UUID, payload: TermCreate) -> TermResponse:
    get_connection(db, connection_id)
    _validate_object_references(db, connection_id, payload.related_tables, payload.related_columns)
    _validate_metric_ids(db, connection_id, payload.related_metric_ids)
    norm_term = normalize_semantic_key(payload.term)
    record = SemanticTerm(
        connection_id=connection_id,
        term=payload.term.strip(),
        normalized_term=norm_term,
        definition=payload.definition.strip(),
        calculation_notes=payload.calculation_notes,
        related_tables=list(payload.related_tables),
        related_columns=list(payload.related_columns),
        related_metric_ids=list(payload.related_metric_ids),
        is_active=payload.is_active,
        is_stale=False,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(f"Business term '{payload.term}' already exists.") from exc
    db.refresh(record)
    resp = TermResponse.model_validate(record)
    resp.synonyms = []
    return resp


def list_terms(
    db: Session, connection_id: uuid.UUID, *, search: str | None = None
) -> list[TermResponse]:
    get_connection(db, connection_id)
    stmt = select(SemanticTerm).where(SemanticTerm.connection_id == connection_id)
    if search:
        norm_q = normalize_semantic_key(search)
        stmt = stmt.where(SemanticTerm.normalized_term.ilike(f"%{norm_q}%"))
    stmt = stmt.order_by(SemanticTerm.term.asc())
    rows = list(db.execute(stmt).scalars().all())
    syn_map: dict[uuid.UUID, list[SynonymResponse]] = defaultdict(list)
    if rows:
        syns = list(
            db.execute(
                select(SemanticSynonym)
                .where(
                    SemanticSynonym.connection_id == connection_id,
                    SemanticSynonym.target_type == "term",
                )
                .order_by(SemanticSynonym.synonym.asc())
            )
            .scalars()
            .all()
        )
        for s in syns:
            if s.term_id:
                syn_map[s.term_id].append(SynonymResponse.model_validate(s))
    result: list[TermResponse] = []
    for r in rows:
        item = TermResponse.model_validate(r)
        item.synonyms = syn_map.get(r.id, [])
        result.append(item)
    return result


def get_term(db: Session, connection_id: uuid.UUID, term_id: uuid.UUID) -> TermResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticTerm).where(
            SemanticTerm.id == term_id,
            SemanticTerm.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Business term not found.")
    resp = TermResponse.model_validate(record)
    resp.synonyms = _term_synonyms(db, connection_id, record.id)
    return resp


def update_term(
    db: Session, connection_id: uuid.UUID, term_id: uuid.UUID, payload: TermUpdate
) -> TermResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticTerm).where(
            SemanticTerm.id == term_id,
            SemanticTerm.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Business term not found.")

    rel_tables = payload.related_tables if payload.related_tables is not None else record.related_tables
    rel_cols = payload.related_columns if payload.related_columns is not None else record.related_columns
    rel_metrics = payload.related_metric_ids if payload.related_metric_ids is not None else record.related_metric_ids
    _validate_object_references(db, connection_id, rel_tables, rel_cols)
    _validate_metric_ids(db, connection_id, rel_metrics)

    record.previous_definition = {
        "term": record.term,
        "definition": record.definition,
        "related_tables": list(record.related_tables),
        "related_columns": list(record.related_columns),
    }

    if payload.term is not None:
        record.term = payload.term.strip()
        record.normalized_term = normalize_semantic_key(payload.term)
    if payload.definition is not None:
        record.definition = payload.definition.strip()
    if payload.calculation_notes is not None:
        record.calculation_notes = payload.calculation_notes
    if payload.related_tables is not None:
        record.related_tables = list(payload.related_tables)
    if payload.related_columns is not None:
        record.related_columns = list(payload.related_columns)
    if payload.related_metric_ids is not None:
        record.related_metric_ids = list(payload.related_metric_ids)
    if payload.is_active is not None:
        record.is_active = payload.is_active
    record.is_stale = False
    record.stale_reason = None

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(f"Business term '{record.term}' already exists.") from exc
    db.refresh(record)
    resp = TermResponse.model_validate(record)
    resp.synonyms = _term_synonyms(db, connection_id, record.id)
    return resp


def delete_term(db: Session, connection_id: uuid.UUID, term_id: uuid.UUID) -> None:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticTerm).where(
            SemanticTerm.id == term_id,
            SemanticTerm.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Business term not found.")
    db.delete(record)
    db.commit()


# ---------------------------------------------------------------------------
# Business Rules
# ---------------------------------------------------------------------------


def create_business_rule(
    db: Session, connection_id: uuid.UUID, payload: BusinessRuleCreate
) -> BusinessRuleResponse:
    get_connection(db, connection_id)
    _validate_object_references(db, connection_id, payload.associated_tables, payload.associated_columns)
    norm_name = normalize_semantic_key(payload.name)
    record = SemanticBusinessRule(
        connection_id=connection_id,
        name=payload.name.strip(),
        normalized_name=norm_name,
        rule_type=payload.rule_type,
        description=payload.description.strip(),
        associated_tables=list(payload.associated_tables),
        associated_columns=list(payload.associated_columns),
        rule_metadata=payload.rule_metadata,
        is_active=payload.is_active,
        is_stale=False,
    )
    db.add(record)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(f"Business rule '{payload.name}' already exists.") from exc
    db.refresh(record)
    return BusinessRuleResponse.model_validate(record)


def list_business_rules(
    db: Session, connection_id: uuid.UUID, *, active_only: bool = False
) -> list[BusinessRuleResponse]:
    get_connection(db, connection_id)
    stmt = select(SemanticBusinessRule).where(SemanticBusinessRule.connection_id == connection_id)
    if active_only:
        stmt = stmt.where(SemanticBusinessRule.is_active.is_(True))
    stmt = stmt.order_by(SemanticBusinessRule.name.asc())
    rows = list(db.execute(stmt).scalars().all())
    return [BusinessRuleResponse.model_validate(r) for r in rows]


def get_business_rule(
    db: Session, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> BusinessRuleResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticBusinessRule).where(
            SemanticBusinessRule.id == rule_id,
            SemanticBusinessRule.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Business rule not found.")
    return BusinessRuleResponse.model_validate(record)


def update_business_rule(
    db: Session,
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    payload: BusinessRuleUpdate,
) -> BusinessRuleResponse:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticBusinessRule).where(
            SemanticBusinessRule.id == rule_id,
            SemanticBusinessRule.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Business rule not found.")

    assoc_tables = payload.associated_tables if payload.associated_tables is not None else record.associated_tables
    assoc_cols = payload.associated_columns if payload.associated_columns is not None else record.associated_columns
    _validate_object_references(db, connection_id, assoc_tables, assoc_cols)

    record.previous_definition = {
        "name": record.name,
        "rule_type": record.rule_type,
        "description": record.description,
        "associated_tables": list(record.associated_tables),
        "associated_columns": list(record.associated_columns),
    }

    if payload.name is not None:
        record.name = payload.name.strip()
        record.normalized_name = normalize_semantic_key(payload.name)
    if payload.rule_type is not None:
        record.rule_type = payload.rule_type
    if payload.description is not None:
        record.description = payload.description.strip()
    if payload.associated_tables is not None:
        record.associated_tables = list(payload.associated_tables)
    if payload.associated_columns is not None:
        record.associated_columns = list(payload.associated_columns)
    if payload.rule_metadata is not None:
        record.rule_metadata = payload.rule_metadata
    if payload.is_active is not None:
        record.is_active = payload.is_active
    record.is_stale = False
    record.stale_reason = None

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise SemanticConflictError(f"Business rule '{record.name}' already exists.") from exc
    db.refresh(record)
    return BusinessRuleResponse.model_validate(record)


def delete_business_rule(
    db: Session, connection_id: uuid.UUID, rule_id: uuid.UUID
) -> None:
    get_connection(db, connection_id)
    record = db.execute(
        select(SemanticBusinessRule).where(
            SemanticBusinessRule.id == rule_id,
            SemanticBusinessRule.connection_id == connection_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise SemanticNotFoundError("Business rule not found.")
    db.delete(record)
    db.commit()


# ---------------------------------------------------------------------------
# Schema Refresh Reconciliation
# ---------------------------------------------------------------------------


def reconcile_semantic_metadata(db: Session, connection_id: uuid.UUID) -> None:
    """
    Reconcile semantic metadata against the current discovered tables/columns
    inside the schema refresh transaction without deleting user-defined definitions.
    """
    db.flush()
    tables = list(
        db.execute(
            select(DiscoveredTable)
            .where(DiscoveredTable.connection_id == connection_id)
            .options(selectinload(DiscoveredTable.columns))
        )
        .scalars()
        .all()
    )
    table_keys = {(t.schema_name, t.table_name) for t in tables}
    table_fq = {f"{t.schema_name}.{t.table_name}" for t in tables}
    col_keys = {
        (t.schema_name, t.table_name, c.column_name)
        for t in tables
        for c in t.columns
    }
    col_fq = {f"{s}.{tbl}.{col}" for s, tbl, col in col_keys}

    for tm in db.execute(
        select(SemanticTableMetadata).where(SemanticTableMetadata.connection_id == connection_id)
    ).scalars():
        if (tm.schema_name, tm.table_name) in table_keys:
            tm.is_stale = False
            tm.stale_reason = None
        else:
            tm.is_stale = True
            tm.stale_reason = f"Referenced table '{tm.schema_name}.{tm.table_name}' is no longer present."

    for cm in db.execute(
        select(SemanticColumnMetadata).where(SemanticColumnMetadata.connection_id == connection_id)
    ).scalars():
        if (cm.schema_name, cm.table_name, cm.column_name) in col_keys:
            cm.is_stale = False
            cm.stale_reason = None
        else:
            cm.is_stale = True
            cm.stale_reason = (
                f"Referenced column '{cm.schema_name}.{cm.table_name}.{cm.column_name}' is no longer present."
            )

    for syn in db.execute(
        select(SemanticSynonym).where(SemanticSynonym.connection_id == connection_id)
    ).scalars():
        if syn.target_type == "table":
            syn.is_stale = (syn.schema_name, syn.table_name) not in table_keys
        elif syn.target_type == "column":
            syn.is_stale = (syn.schema_name, syn.table_name, syn.column_name) not in col_keys

    def _missing_refs(refs_tables: list[str], refs_cols: list[str]) -> list[str]:
        missing = [t for t in refs_tables if t not in table_fq]
        missing.extend(c for c in refs_cols if c not in col_fq)
        return missing

    for metric in db.execute(
        select(SemanticMetric).where(SemanticMetric.connection_id == connection_id)
    ).scalars():
        missing = _missing_refs(metric.referenced_tables or [], metric.referenced_columns or [])
        if missing:
            metric.is_stale = True
            metric.stale_reason = f"Missing referenced object(s): {', '.join(missing)}"
        else:
            metric.is_stale = False
            metric.stale_reason = None

    for term in db.execute(
        select(SemanticTerm).where(SemanticTerm.connection_id == connection_id)
    ).scalars():
        missing = _missing_refs(term.related_tables or [], term.related_columns or [])
        if missing:
            term.is_stale = True
            term.stale_reason = f"Missing referenced object(s): {', '.join(missing)}"
        else:
            term.is_stale = False
            term.stale_reason = None

    for rule in db.execute(
        select(SemanticBusinessRule).where(SemanticBusinessRule.connection_id == connection_id)
    ).scalars():
        missing = _missing_refs(rule.associated_tables or [], rule.associated_columns or [])
        if missing:
            rule.is_stale = True
            rule.stale_reason = f"Missing referenced object(s): {', '.join(missing)}"
        else:
            rule.is_stale = False
            rule.stale_reason = None
