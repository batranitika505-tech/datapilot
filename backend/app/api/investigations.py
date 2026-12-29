import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.investigation import (
    InvestigationCreate,
    InvestigationDetailResponse,
    InvestigationListResponse,
    InvestigationResponse,
)
from app.schemas.query import QueryHistoryItem, QueryHistoryResponse
from app.services import investigation as investigation_service
from app.services.connection import ConnectionNotFoundError
from app.services.investigation import (
    InvestigationNotFoundError,
    InvestigationServiceError,
)

router = APIRouter(
    prefix="/api/investigations",
    tags=["Investigations"],
)


@router.post("", response_model=InvestigationResponse, status_code=201)
def create_investigation(
    payload: InvestigationCreate,
    db: Session = Depends(get_db),
):
    try:
        return investigation_service.create_investigation(db, payload)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except InvestigationServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.get("", response_model=InvestigationListResponse)
def list_investigations(
    connection_id: uuid.UUID | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    try:
        items, total = investigation_service.list_investigations(
            db,
            connection_id=connection_id,
            status=status,
            limit=limit,
            offset=offset,
        )
        return InvestigationListResponse(
            items=items,
            total=total,
            limit=limit,
            offset=offset,
        )
    except InvestigationServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.get("/{investigation_id}", response_model=InvestigationDetailResponse)
def get_investigation(
    investigation_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return investigation_service.get_investigation_detail(db, investigation_id)
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except InvestigationServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.get("/{investigation_id}/queries", response_model=QueryHistoryResponse)
def get_investigation_queries(
    investigation_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    try:
        items, total = investigation_service.list_investigation_queries(
            db,
            investigation_id,
            limit=limit,
            offset=offset,
        )
        return QueryHistoryResponse(
            items=[QueryHistoryItem.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except InvestigationServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)
