import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_analyst_or_admin
from app.database import get_db
from app.llm import LLMProvider
from app.models.auth import User
from app.schemas.combined_investigation import (
    CombinedInvestigationRequest,
    CombinedInvestigationResponse,
)
from app.schemas.investigation import (
    InvestigationCreate,
    InvestigationDetailResponse,
    InvestigationListResponse,
    InvestigationResponse,
)
from app.schemas.orchestration import (
    InvestigationPlanResponse,
    OrchestratedInvestigationResponse,
    OrchestrateInvestigationRequest,
)
from app.schemas.query import QueryHistoryItem, QueryHistoryResponse
from app.schemas.verification import (
    InvestigationVerificationResponse,
    VerifyInvestigationRequest,
)
from app.services import claim_verification as verification_service
from app.services import combined_investigation as combined_service
from app.services import investigation as investigation_service
from app.services import investigation_executor as executor_service
from app.services.combined_investigation import (
    CombinedInvestigationError,
    CombinedInvestigationNotFoundError,
    CombinedInvestigationValidationError,
)
from app.services.connection import ConnectionNotFoundError
from app.services.embedding_service import EmbeddingProvider
from app.services.investigation import (
    InvestigationNotFoundError,
    InvestigationServiceError,
)
from app.services.investigation_executor import InvestigationConflictError
from app.services.investigation_planner import PlanValidationError

router = APIRouter(
    prefix="/api/investigations",
    tags=["Investigations"],
)


def get_combined_llm_provider() -> LLMProvider | None:
    """FastAPI dependency hook for injecting an LLMProvider in tests."""
    return None


def get_combined_embedding_provider() -> EmbeddingProvider | None:
    """FastAPI dependency hook for injecting an EmbeddingProvider in tests."""
    return None


@router.post("/combined", response_model=CombinedInvestigationResponse, status_code=200)
def run_combined_investigation(
    payload: CombinedInvestigationRequest,
    db: Session = Depends(get_db),
    llm_provider: LLMProvider | None = Depends(get_combined_llm_provider),
    embedding_provider: EmbeddingProvider | None = Depends(get_combined_embedding_provider),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return combined_service.run_combined_investigation(
            db,
            request=payload,
            llm_provider=llm_provider,
            embedding_provider=embedding_provider,
            owner_id=current_user.id,
        )
    except CombinedInvestigationValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except (ConnectionNotFoundError, InvestigationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except CombinedInvestigationError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.get("/combined/{combined_id}", response_model=CombinedInvestigationResponse)
def get_combined_investigation(
    combined_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return combined_service.get_combined_investigation(
            db, combined_id, owner_id=current_user.id
        )
    except CombinedInvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except CombinedInvestigationError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


def get_orchestration_llm_provider() -> LLMProvider | None:
    """FastAPI dependency hook for injecting an LLMProvider in Phase 12 tests."""
    return None


def get_orchestration_embedding_provider() -> EmbeddingProvider | None:
    """FastAPI dependency hook for injecting an EmbeddingProvider in Phase 12 tests."""
    return None


@router.post("/orchestrate", response_model=OrchestratedInvestigationResponse, status_code=200)
def orchestrate_investigation(
    payload: OrchestrateInvestigationRequest,
    db: Session = Depends(get_db),
    llm_provider: LLMProvider | None = Depends(get_orchestration_llm_provider),
    embedding_provider: EmbeddingProvider | None = Depends(get_orchestration_embedding_provider),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return executor_service.orchestrate_investigation(
            db,
            request=payload,
            llm_provider=llm_provider,
            embedding_provider=embedding_provider,
            owner_id=current_user.id,
        )
    except (ConnectionNotFoundError, InvestigationNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PlanValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.message)


@router.get("/{investigation_id}/plan", response_model=InvestigationPlanResponse)
def get_investigation_plan(
    investigation_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return executor_service.get_investigation_plan(
            db, investigation_id, owner_id=current_user.id
        )
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.post("/{investigation_id}/resume", response_model=OrchestratedInvestigationResponse)
def resume_investigation(
    investigation_id: uuid.UUID,
    db: Session = Depends(get_db),
    llm_provider: LLMProvider | None = Depends(get_orchestration_llm_provider),
    embedding_provider: EmbeddingProvider | None = Depends(get_orchestration_embedding_provider),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return executor_service.resume_investigation(
            db,
            investigation_id,
            llm_provider=llm_provider,
            embedding_provider=embedding_provider,
            owner_id=current_user.id,
        )
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except InvestigationConflictError as exc:
        raise HTTPException(status_code=409, detail=exc.message)


def get_verification_llm_provider() -> LLMProvider | None:
    """FastAPI dependency hook for injecting an LLMProvider in Phase 14 verification tests."""
    return None


@router.post("/{investigation_id}/verify", response_model=InvestigationVerificationResponse)
def verify_investigation(
    investigation_id: uuid.UUID,
    payload: VerifyInvestigationRequest = VerifyInvestigationRequest(),
    db: Session = Depends(get_db),
    llm_provider: LLMProvider | None = Depends(get_verification_llm_provider),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return verification_service.verify_investigation_findings(
            db,
            investigation_id=investigation_id,
            request=payload,
            llm_provider=llm_provider,
            owner_id=current_user.id,
        )
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.get("/{investigation_id}/verification", response_model=InvestigationVerificationResponse)
def get_investigation_verification(
    investigation_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return verification_service.get_investigation_verification(
            db,
            investigation_id=investigation_id,
            owner_id=current_user.id,
        )
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.post("", response_model=InvestigationResponse, status_code=201)
def create_investigation(
    payload: InvestigationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return investigation_service.create_investigation(
            db, payload, owner_id=current_user.id
        )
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
    current_user: User = Depends(get_current_user),
):
    try:
        items, total = investigation_service.list_investigations(
            db,
            connection_id=connection_id,
            status=status,
            limit=limit,
            offset=offset,
            owner_id=current_user.id,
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
    current_user: User = Depends(get_current_user),
):
    try:
        return investigation_service.get_investigation_detail(
            db, investigation_id, owner_id=current_user.id
        )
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
    current_user: User = Depends(get_current_user),
):
    try:
        items, total = investigation_service.list_investigation_queries(
            db,
            investigation_id,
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
    except InvestigationNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except InvestigationServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)
