import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_analyst_or_admin
from app.database import get_db
from app.models.auth import User
from app.schemas.analysis import AnalysisRunRequest, AnalysisRunResponse
from app.services import analysis_execution as analysis_service
from app.services.analysis_execution import AnalysisNotFoundError, AnalysisServiceError

router = APIRouter(
    prefix="/api/analysis",
    tags=["Analysis"],
)


@router.post("/run", response_model=AnalysisRunResponse)
def run_analysis(
    payload: AnalysisRunRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return analysis_service.execute_analysis_run(db, request=payload, owner_id=current_user.id)
    except AnalysisNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except AnalysisServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.get("/{analysis_id}", response_model=AnalysisRunResponse)
def get_analysis(
    analysis_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return analysis_service.get_analysis_run(db, analysis_id, owner_id=current_user.id)
    except AnalysisNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except AnalysisServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)
