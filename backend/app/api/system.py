from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import require_admin
from app.database import engine, get_db
from app.models.auth import User
from app.models.automation import AutomationExecution
from app.models.connection import DatabaseConnection
from app.models.dataset import Dataset
from app.models.document import Document
from app.models.investigation import Investigation
from app.services.security import RateLimitBackendUnavailableError, auth_rate_limiter

router = APIRouter(tags=["System"])


@router.get("/")
def home():
    return {
        "message": "Welcome to DataPilot AI!"
    }


@router.get("/health/live")
def liveness_health():
    return {"status": "alive"}


@router.get("/health/db")
def database_health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        return {
            "status": "healthy",
            "database": "connected"
        }

    except SQLAlchemyError:
        raise HTTPException(
            status_code=503,
            detail="Database connection failed"
        )


@router.get("/health/ready")
def readiness_health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Database readiness check failed")

    backend_name = auth_rate_limiter.backend_name
    try:
        ok = auth_rate_limiter.ping()
    except RateLimitBackendUnavailableError:
        raise HTTPException(status_code=503, detail="Rate-limiting backend unavailable")
    if not ok:
        raise HTTPException(status_code=503, detail="Rate-limiting backend unavailable")

    return {
        "status": "ready",
        "database": "connected",
        "rate_limiter": backend_name,
    }


@router.get("/api/system/observability")
def system_observability(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    inv_counts = {
        status: int(cnt)
        for status, cnt in db.execute(
            select(Investigation.status, func.count(Investigation.id)).group_by(Investigation.status)
        ).all()
    }
    doc_counts = {
        status: int(cnt)
        for status, cnt in db.execute(
            select(Document.status, func.count(Document.id)).group_by(Document.status)
        ).all()
    }
    auto_counts = {
        status: int(cnt)
        for status, cnt in db.execute(
            select(AutomationExecution.status, func.count(AutomationExecution.id)).group_by(
                AutomationExecution.status
            )
        ).all()
    }
    datasets_count = int(db.execute(select(func.count(Dataset.id))).scalar() or 0)
    connections_count = int(db.execute(select(func.count(DatabaseConnection.id))).scalar() or 0)
    return {
        "database": "connected",
        "rate_limiter": auth_rate_limiter.backend_name,
        "investigations_by_status": inv_counts,
        "documents_by_status": doc_counts,
        "automation_executions_by_status": auto_counts,
        "datasets_count": datasets_count,
        "connections_count": connections_count,
    }

