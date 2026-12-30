import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_session_and_user
from app.database import get_db
from app.models.auth import User
from app.services import connection as connection_service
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
from app.services import semantic_metadata as semantic_service
from app.services.connection import ConnectionNotFoundError
from app.services.semantic_metadata import (
    SemanticConflictError,
    SemanticNotFoundError,
    SemanticValidationError,
)

def _require_semantic_access(
    connection_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    resolved=Depends(get_current_session_and_user),
) -> User:
    user, _ = resolved
    if request.method.upper() != "GET" and user.role not in ("admin", "analyst"):
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions. Viewer accounts are read-only.",
        )
    try:
        connection_service.get_connection(db, connection_id, owner_id=user.id)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return user


router = APIRouter(
    prefix="/api/connections/{connection_id}/semantic",
    tags=["Semantic Metadata"],
    dependencies=[Depends(_require_semantic_access)],
)


# --- Table & Column Descriptions ---


@router.put("/tables/{schema_name}/{table_name}", response_model=TableSemanticResponse)
def upsert_table_semantic_metadata(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    payload: TableSemanticUpsert,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.upsert_table_semantic(
            db, connection_id, schema_name, table_name, payload
        )
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/tables/{schema_name}/{table_name}", response_model=TableSemanticResponse)
def get_table_semantic_metadata(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.get_table_semantic(db, connection_id, schema_name, table_name)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete(
    "/tables/{schema_name}/{table_name}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_table_semantic_metadata(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    db: Session = Depends(get_db),
):
    try:
        semantic_service.delete_table_semantic(db, connection_id, schema_name, table_name)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.put(
    "/tables/{schema_name}/{table_name}/columns/{column_name}",
    response_model=ColumnSemanticResponse,
)
def upsert_column_semantic_metadata(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
    payload: ColumnSemanticUpsert,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.upsert_column_semantic(
            db, connection_id, schema_name, table_name, column_name, payload
        )
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get(
    "/tables/{schema_name}/{table_name}/columns/{column_name}",
    response_model=ColumnSemanticResponse,
)
def get_column_semantic_metadata(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.get_column_semantic(
            db, connection_id, schema_name, table_name, column_name
        )
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete(
    "/tables/{schema_name}/{table_name}/columns/{column_name}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_column_semantic_metadata(
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    column_name: str,
    db: Session = Depends(get_db),
):
    try:
        semantic_service.delete_column_semantic(
            db, connection_id, schema_name, table_name, column_name
        )
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- Synonyms ---


@router.post("/synonyms", response_model=SynonymResponse, status_code=status.HTTP_201_CREATED)
def create_semantic_synonym(
    connection_id: uuid.UUID,
    payload: SynonymCreate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.create_synonym(db, connection_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/synonyms", response_model=list[SynonymResponse])
def list_semantic_synonyms(
    connection_id: uuid.UUID,
    target_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.list_synonyms(
            db, connection_id, target_type=target_type, search=search
        )
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.patch("/synonyms/{synonym_id}", response_model=SynonymResponse)
def update_semantic_synonym(
    connection_id: uuid.UUID,
    synonym_id: uuid.UUID,
    payload: SynonymUpdate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.update_synonym(db, connection_id, synonym_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.delete("/synonyms/{synonym_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_semantic_synonym(
    connection_id: uuid.UUID,
    synonym_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        semantic_service.delete_synonym(db, connection_id, synonym_id)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- Metrics ---


@router.post("/metrics", response_model=MetricResponse, status_code=status.HTTP_201_CREATED)
def create_semantic_metric(
    connection_id: uuid.UUID,
    payload: MetricCreate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.create_metric(db, connection_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/metrics", response_model=list[MetricResponse])
def list_semantic_metrics(
    connection_id: uuid.UUID,
    active_only: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.list_metrics(db, connection_id, active_only=active_only)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/metrics/{metric_id}", response_model=MetricResponse)
def get_semantic_metric(
    connection_id: uuid.UUID,
    metric_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.get_metric(db, connection_id, metric_id)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.patch("/metrics/{metric_id}", response_model=MetricResponse)
def update_semantic_metric(
    connection_id: uuid.UUID,
    metric_id: uuid.UUID,
    payload: MetricUpdate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.update_metric(db, connection_id, metric_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/metrics/{metric_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_semantic_metric(
    connection_id: uuid.UUID,
    metric_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        semantic_service.delete_metric(db, connection_id, metric_id)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- Business Terms ---


@router.post("/terms", response_model=TermResponse, status_code=status.HTTP_201_CREATED)
def create_semantic_term(
    connection_id: uuid.UUID,
    payload: TermCreate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.create_term(db, connection_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/terms", response_model=list[TermResponse])
def list_semantic_terms(
    connection_id: uuid.UUID,
    search: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.list_terms(db, connection_id, search=search)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/terms/{term_id}", response_model=TermResponse)
def get_semantic_term(
    connection_id: uuid.UUID,
    term_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.get_term(db, connection_id, term_id)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.patch("/terms/{term_id}", response_model=TermResponse)
def update_semantic_term(
    connection_id: uuid.UUID,
    term_id: uuid.UUID,
    payload: TermUpdate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.update_term(db, connection_id, term_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/terms/{term_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_semantic_term(
    connection_id: uuid.UUID,
    term_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        semantic_service.delete_term(db, connection_id, term_id)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# --- Business Rules ---


@router.post("/rules", response_model=BusinessRuleResponse, status_code=status.HTTP_201_CREATED)
def create_semantic_rule(
    connection_id: uuid.UUID,
    payload: BusinessRuleCreate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.create_business_rule(db, connection_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/rules", response_model=list[BusinessRuleResponse])
def list_semantic_rules(
    connection_id: uuid.UUID,
    active_only: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.list_business_rules(db, connection_id, active_only=active_only)
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/rules/{rule_id}", response_model=BusinessRuleResponse)
def get_semantic_rule(
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.get_business_rule(db, connection_id, rule_id)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.patch("/rules/{rule_id}", response_model=BusinessRuleResponse)
def update_semantic_rule(
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    payload: BusinessRuleUpdate,
    db: Session = Depends(get_db),
):
    try:
        return semantic_service.update_business_rule(db, connection_id, rule_id, payload)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except SemanticConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except SemanticValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_semantic_rule(
    connection_id: uuid.UUID,
    rule_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        semantic_service.delete_business_rule(db, connection_id, rule_id)
    except (ConnectionNotFoundError, SemanticNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
