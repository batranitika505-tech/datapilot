from dataclasses import asdict
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_user, require_analyst_or_admin
from app.database import get_db
from app.models.auth import User
from app.services.security import record_audit_event
from app.schemas.connection import (
    ConnectionCreate,
    ConnectionResponse,
    ConnectionTestResponse,
    ConnectionUpdate,
    DiscoveredSchemaResponse,
    DiscoveredTableDetail,
    DiscoveredTableSummary,
    SchemaRefreshResponse,
)
from app.services import connection as connection_service
from app.services.connection import (
    ConnectionConfigurationError,
    ConnectionConflictError,
    ConnectionNotFoundError,
    ConnectionPersistenceError,
)
from app.services import schema_metadata as metadata_service
from app.services.schema_discovery import SchemaDiscoveryError
from app.services.schema_metadata import (
    AmbiguousTableError,
    MetadataPersistenceError,
    TableNotFoundError,
)

router = APIRouter(
    prefix="/api/connections",
    tags=["Connections"],
)


@router.post("", response_model=ConnectionResponse, status_code=201)
def register_connection(
    payload: ConnectionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return connection_service.create_connection(
            db,
            name=payload.name,
            db_type=payload.db_type,
            host=payload.host,
            port=payload.port,
            database_name=payload.database_name,
            username=payload.username,
            password=payload.password,
            execution_username=payload.execution_username,
            execution_password=payload.execution_password,
            ssl_mode=payload.ssl_mode,
            owner_id=current_user.id,
        )
    except ConnectionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ConnectionConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except ConnectionPersistenceError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("", response_model=list[ConnectionResponse])
def list_connections(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return connection_service.list_connections(db, owner_id=current_user.id)
    except ConnectionPersistenceError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{connection_id}", response_model=ConnectionResponse)
def get_connection(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return connection_service.get_connection(db, connection_id, owner_id=current_user.id)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ConnectionPersistenceError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.patch("/{connection_id}", response_model=ConnectionResponse)
def update_connection(
    connection_id: uuid.UUID,
    payload: ConnectionUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return connection_service.update_connection(
            db,
            connection_id,
            name=payload.name,
            host=payload.host,
            port=payload.port,
            database_name=payload.database_name,
            username=payload.username,
            password=payload.password,
            execution_username=payload.execution_username,
            execution_password=payload.execution_password,
            ssl_mode=payload.ssl_mode,
            clear_ssl_mode=payload.clear_ssl_mode,
            owner_id=current_user.id,
        )
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ConnectionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ConnectionConfigurationError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except ConnectionPersistenceError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.delete("/{connection_id}", status_code=204)
def delete_connection(
    connection_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        connection_service.delete_connection(db, connection_id, owner_id=current_user.id)
        record_audit_event(
            db,
            event_type="resource_deleted",
            actor_user_id=current_user.id,
            resource_type="database_connection",
            resource_id=str(connection_id),
            success=True,
            ip_address=get_client_ip(request),
        )
        return Response(status_code=204)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ConnectionPersistenceError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/{connection_id}/test", response_model=ConnectionTestResponse)
def test_connection(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        result = connection_service.test_connection(db, connection_id, owner_id=current_user.id)
        return ConnectionTestResponse(**asdict(result))
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ConnectionPersistenceError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{connection_id}/schemas", response_model=list[DiscoveredSchemaResponse])
def list_connection_schemas(
    connection_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return metadata_service.get_stored_schemas(db, connection_id)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (ConnectionPersistenceError, MetadataPersistenceError) as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{connection_id}/tables", response_model=list[DiscoveredTableSummary])
def list_connection_tables(
    connection_id: uuid.UUID,
    schema_name: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return metadata_service.get_stored_tables(db, connection_id, schema_name=schema_name)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (ConnectionPersistenceError, MetadataPersistenceError) as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/{connection_id}/tables/{table}", response_model=DiscoveredTableDetail)
def inspect_connection_table(
    connection_id: uuid.UUID,
    table: str,
    schema_name: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        return metadata_service.get_stored_table_detail(
            db,
            connection_id,
            table_name=table,
            schema_name=schema_name,
        )
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except TableNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except AmbiguousTableError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (ConnectionPersistenceError, MetadataPersistenceError) as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/{connection_id}/refresh", response_model=SchemaRefreshResponse)
def refresh_connection_metadata(
    connection_id: uuid.UUID,
    include_system_schemas: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        connection_service.get_connection(db, connection_id, owner_id=current_user.id)
        result = metadata_service.refresh_connection_schema(
            db,
            connection_id,
            include_system_schemas=include_system_schemas,
        )
        return SchemaRefreshResponse(**asdict(result))
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SchemaDiscoveryError as exc:
        status = 503 if exc.category in ("server_unavailable", "connection_timeout", "unreachable_host") else 502
        raise HTTPException(status_code=status, detail=exc.message)
    except (ConnectionConfigurationError, ConnectionPersistenceError, MetadataPersistenceError) as exc:
        raise HTTPException(status_code=500, detail=str(exc))
