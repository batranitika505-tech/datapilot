import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database import get_db
from app.models.auth import User
from app.schemas.verification import (
    FindingEvidenceLinkResponse,
    FindingResponse,
    VerificationRunResponse,
)
from app.services import claim_verification as verification_service
from app.services.claim_verification import FindingNotFoundError

router = APIRouter(
    prefix="/api/findings",
    tags=["Verification"],
)


@router.get("/{finding_id}", response_model=FindingResponse)
def get_finding(
    finding_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return verification_service.get_finding_detail(db, finding_id, owner_id=current_user.id)
    except FindingNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.get("/{finding_id}/evidence", response_model=list[FindingEvidenceLinkResponse])
def get_finding_evidence(
    finding_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return verification_service.get_finding_evidence(db, finding_id, owner_id=current_user.id)
    except FindingNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)


@router.get("/{finding_id}/verification", response_model=list[VerificationRunResponse])
def get_finding_verification(
    finding_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return verification_service.get_finding_verification(db, finding_id, owner_id=current_user.id)
    except FindingNotFoundError as exc:
        raise HTTPException(status_code=404, detail=exc.message)
