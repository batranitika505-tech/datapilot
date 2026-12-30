import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_analyst_or_admin
from app.database import get_db
from app.models.auth import User
from app.services import connection as connection_service
from app.schemas.context import (
    ColumnContextItem,
    ContextRetrieveRequest,
    ContextRetrieveResponse,
    JoinPathItem,
    RelationshipContextItem,
    SchemaContextOverview,
    TableContextItem,
)
from app.services import context_retrieval as retrieval_service
from app.services import join_path as join_path_service
from app.services import schema_context as context_service
from app.services.connection import ConnectionNotFoundError
from app.services.schema_metadata import TableNotFoundError

router = APIRouter(
    prefix="/api/connections/{connection_id}/context",
    tags=["Database Context"],
)


@router.get("", response_model=SchemaContextOverview)
def get_connection_context(
    connection_id: uuid.UUID,
    schema_name: str | None = Query(default=None),
    table_filter: str | None = Query(default=None),
    max_tables: int | None = Query(default=None, ge=1, le=50),
    max_columns: int | None = Query(default=None, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return context_service.get_schema_context_overview(
            db,
            connection_id,
            schema_name=schema_name,
            table_filter=table_filter,
            max_tables=max_tables,
            max_columns=max_columns,
        )
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/tables", response_model=list[TableContextItem])
def list_context_tables(
    connection_id: uuid.UUID,
    schema_name: str | None = Query(default=None),
    table_filter: str | None = Query(default=None),
    max_tables: int | None = Query(default=None, ge=1, le=50),
    max_columns: int | None = Query(default=None, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        overview = context_service.get_schema_context_overview(
            db,
            connection_id,
            schema_name=schema_name,
            table_filter=table_filter,
            max_tables=max_tables,
            max_columns=max_columns,
        )
        return overview.tables
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/tables/{schema_name}/{table_name}", response_model=TableContextItem)
def get_context_table_detail(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return context_service.get_table_context(db, connection_id, schema_name, table_name)
    except (ConnectionNotFoundError, TableNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/tables/{schema_name}/{table_name}/columns", response_model=list[ColumnContextItem])
def get_context_table_columns(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_names: list[str] | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        tbl = context_service.get_table_context(
            db,
            connection_id,
            schema_name,
            table_name,
            column_names=column_names,
        )
        return tbl.columns
    except (ConnectionNotFoundError, TableNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/relationships", response_model=list[RelationshipContextItem])
def list_context_relationships(
    connection_id: uuid.UUID,
    schema_name: str | None = Query(default=None),
    table_name: str | None = Query(default=None),
    max_relationships: int | None = Query(default=None, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return context_service.get_relationships_context(
            db,
            connection_id,
            schema_name=schema_name,
            table_name=table_name,
            max_relationships=max_relationships,
        )
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/join-path", response_model=list[JoinPathItem])
def discover_join_path(
    connection_id: uuid.UUID,
    source_table: str = Query(..., min_length=3),
    target_table: str = Query(..., min_length=3),
    max_depth: int | None = Query(default=None, ge=1, le=6),
    max_paths: int = Query(default=10, ge=1, le=25),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return join_path_service.discover_join_paths(
            db,
            connection_id,
            source_table=source_table,
            target_table=target_table,
            max_depth=max_depth,
            max_paths=max_paths,
        )
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/retrieve", response_model=ContextRetrieveResponse)
def retrieve_question_context(
    connection_id: uuid.UUID,
    payload: ContextRetrieveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return retrieval_service.retrieve_context_for_question(db, connection_id, payload)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
