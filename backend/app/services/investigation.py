import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, load_only

from app.models.investigation import Investigation
from app.models.query_execution import QueryExecution
from app.schemas.investigation import (
    InvestigationCreate,
    InvestigationDetailResponse,
    InvestigationResponse,
)
from app.schemas.query import QueryHistoryItem
from app.services.connection import get_connection


class InvestigationServiceError(Exception):
    """Base exception for investigation service operations."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


class InvestigationNotFoundError(InvestigationServiceError):
    """Raised when an investigation does not exist."""


def _history_load_only():
    return load_only(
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


def create_investigation(
    db: Session,
    payload: InvestigationCreate,
    *,
    owner_id: uuid.UUID | None = None,
) -> InvestigationResponse:
    if payload.connection_id is not None:
        get_connection(db, payload.connection_id, owner_id=owner_id)

    record = Investigation(
        owner_id=owner_id,
        title=payload.title,
        original_question=payload.original_question,
        connection_id=payload.connection_id,
        status="active",
    )
    try:
        db.add(record)
        db.commit()
        db.refresh(record)
        return InvestigationResponse(
            id=record.id,
            title=record.title,
            original_question=record.original_question,
            status=record.status,
            connection_id=record.connection_id,
            created_at=record.created_at,
            updated_at=record.updated_at,
            query_count=0,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise InvestigationServiceError("database_error", "Failed to create investigation.") from exc


def list_investigations(
    db: Session,
    *,
    connection_id: uuid.UUID | None = None,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
    owner_id: uuid.UUID | None = None,
) -> tuple[list[InvestigationResponse], int]:
    try:
        filters = []
        if owner_id is not None:
            filters.append(Investigation.owner_id == owner_id)
        if connection_id is not None:
            filters.append(Investigation.connection_id == connection_id)
        if status is not None:
            filters.append(Investigation.status == status)

        total = int(
            db.execute(select(func.count(Investigation.id)).where(*filters)).scalar_one()
        )
        rows = list(
            db.execute(
                select(Investigation)
                .where(*filters)
                .order_by(Investigation.created_at.desc(), Investigation.id.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        if not rows:
            return [], total

        inv_ids = [r.id for r in rows]
        counts_rows = db.execute(
            select(QueryExecution.investigation_id, func.count(QueryExecution.id))
            .where(QueryExecution.investigation_id.in_(inv_ids))
            .group_by(QueryExecution.investigation_id)
        ).all()
        counts_map = {inv_id: int(cnt) for inv_id, cnt in counts_rows}

        items = [
            InvestigationResponse(
                id=r.id,
                title=r.title,
                original_question=r.original_question,
                status=r.status,
                connection_id=r.connection_id,
                created_at=r.created_at,
                updated_at=r.updated_at,
                query_count=counts_map.get(r.id, 0),
            )
            for r in rows
        ]
        return items, total
    except SQLAlchemyError as exc:
        raise InvestigationServiceError("database_error", "Failed to list investigations.") from exc


def get_investigation_detail(
    db: Session,
    investigation_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> InvestigationDetailResponse:
    try:
        inv = db.get(Investigation, investigation_id)
    except SQLAlchemyError as exc:
        raise InvestigationServiceError("database_error", "Failed to retrieve investigation.") from exc

    if inv is None or (owner_id is not None and inv.owner_id != owner_id):
        raise InvestigationNotFoundError("not_found", "Investigation not found.")

    queries = list(
        db.execute(
            select(QueryExecution)
            .options(_history_load_only())
            .where(QueryExecution.investigation_id == investigation_id)
            .order_by(QueryExecution.created_at.desc(), QueryExecution.id.desc())
        )
        .scalars()
        .all()
    )
    return InvestigationDetailResponse(
        id=inv.id,
        title=inv.title,
        original_question=inv.original_question,
        status=inv.status,
        connection_id=inv.connection_id,
        created_at=inv.created_at,
        updated_at=inv.updated_at,
        query_count=len(queries),
        queries=[QueryHistoryItem.model_validate(q) for q in queries],
    )


def list_investigation_queries(
    db: Session,
    investigation_id: uuid.UUID,
    *,
    limit: int = 20,
    offset: int = 0,
    owner_id: uuid.UUID | None = None,
) -> tuple[list[QueryExecution], int]:
    try:
        inv = db.get(Investigation, investigation_id)
    except SQLAlchemyError as exc:
        raise InvestigationServiceError("database_error", "Failed to retrieve investigation.") from exc

    if inv is None or (owner_id is not None and inv.owner_id != owner_id):
        raise InvestigationNotFoundError("not_found", "Investigation not found.")

    total = int(
        db.execute(
            select(func.count(QueryExecution.id)).where(
                QueryExecution.investigation_id == investigation_id
            )
        ).scalar_one()
    )
    items = list(
        db.execute(
            select(QueryExecution)
            .options(_history_load_only())
            .where(QueryExecution.investigation_id == investigation_id)
            .order_by(QueryExecution.created_at.desc(), QueryExecution.id.desc())
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return items, total
