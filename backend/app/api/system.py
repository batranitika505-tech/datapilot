from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.database import engine
from app.services.security import RateLimitBackendUnavailableError, auth_rate_limiter

router = APIRouter(tags=["System"])


@router.get("/")
def home():
    return {
        "message": "Welcome to DataPilot AI!"
    }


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

