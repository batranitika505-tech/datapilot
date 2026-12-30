import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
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
):
    try:
        return analysis_service.execute_analysis_run(db, request=payload)
    except AnalysisNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except AnalysisServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)


@router.get("/{analysis_id}", response_model=AnalysisRunResponse)
def get_analysis(
    analysis_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    try:
        return analysis_service.get_analysis_run(db, analysis_id)
    except AnalysisNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
    except AnalysisServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)
