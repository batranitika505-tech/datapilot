from datetime import datetime
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_analyst_or_admin
from app.database import get_db
from app.models.auth import User
from app.schemas.query import (
    QueryExecuteRequest,
    QueryExecutionResponse,
    QueryHistoryItem,
    QueryHistoryResponse,
    QueryRerunRequest,
)
from app.services.connection import ConnectionNotFoundError
from app.services.generated_sql_validation import GeneratedSQLValidationError
from app.services import query_execution as query_service
from app.services.query_execution import (
    QueryConfigurationError,
    QueryExecutionError,
    QueryNotFoundError,
    QueryPermissionError,
    QueryTimeoutError,
)
from app.services.sql_validation import SQLValidationError

router = APIRouter(
    prefix="/api/queries",
    tags=["Queries"],
)


@router.post("/execute", response_model=QueryExecutionResponse)
def execute_sql_query(
    payload: QueryExecuteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        record = query_service.execute_query(
            db,
            sql_text=payload.sql,
            connection_id=payload.connection_id,
            parameters=payload.parameters,
            investigation_id=payload.investigation_id,
            owner_id=current_user.id,
        )
        return query_service.build_reopen_response(db, record)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SQLValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except QueryConfigurationError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except QueryPermissionError as exc:
        raise HTTPException(status_code=403, detail=exc.message)
    except QueryTimeoutError as exc:
        raise HTTPException(status_code=504, detail=exc.message)
    except QueryExecutionError as exc:
        status = (
            503
            if exc.category in ("server_unavailable", "unreachable_host", "connection_timeout")
            else 400
        )
        raise HTTPException(status_code=status, detail=exc.message)


@router.get("/history", response_model=QueryHistoryResponse)
def get_query_history(
    connection_id: uuid.UUID | None = Query(default=None),
    investigation_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    query_source: str | None = Query(default=None),
    dataset_id: uuid.UUID | None = Query(default=None),
    start_date: datetime | None = Query(default=None),
    end_date: datetime | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        items, total = query_service.list_query_history(
            db,
            connection_id=connection_id,
            investigation_id=investigation_id,
            status=status,
            query_source=query_source,
            dataset_id=dataset_id,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=offset,
            owner_id=current_user.id,
        )
        return QueryHistoryResponse(
            items=[QueryHistoryItem.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )
    except QueryExecutionError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.get("/{query_id}", response_model=QueryExecutionResponse)
def get_query_execution(
    query_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        record = query_service.get_query_execution(db, query_id, owner_id=current_user.id)
        return query_service.build_reopen_response(db, record)
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except QueryExecutionError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.post("/{query_id}/rerun", response_model=QueryExecutionResponse)
def rerun_query_execution(
    query_id: uuid.UUID,
    payload: QueryRerunRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    req = payload or QueryRerunRequest()
    try:
        record = query_service.rerun_query_execution(
            db,
            query_id,
            parameters=req.parameters,
            investigation_id=req.investigation_id,
            owner_id=current_user.id,
        )
        return query_service.build_reopen_response(db, record)
    except QueryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (SQLValidationError, GeneratedSQLValidationError) as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except QueryConfigurationError as exc:
        status_code = 409 if exc.category in ("connection_unavailable", "rerun_ineligible") else 400
        raise HTTPException(status_code=status_code, detail=exc.message)
    except QueryPermissionError as exc:
        raise HTTPException(status_code=403, detail=exc.message)
    except QueryTimeoutError as exc:
        raise HTTPException(status_code=504, detail=exc.message)
    except QueryExecutionError as exc:
        status_code = (
            503
            if exc.category in ("server_unavailable", "unreachable_host", "connection_timeout")
            else 400
        )
        raise HTTPException(status_code=status_code, detail=exc.message)
