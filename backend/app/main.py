from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import api_router
from app.database import engine
from app.services.connection_manager import connection_manager
from app.services.query_execution import query_engine_pool
from app.services.security import auth_rate_limiter

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Application startup
    auth_rate_limiter.startup()
    try:
        yield
    finally:
        # Application shutdown: gracefully dispose application, external, query engines, and rate-limiter connections
        auth_rate_limiter.close()
        query_engine_pool.dispose_all()
        connection_manager.dispose_all()
        engine.dispose()


def create_app() -> FastAPI:
    """Application factory for DataPilot AI."""
    app = FastAPI(
        title="DataPilot AI",
        description="Evidence-driven AI data investigation platform",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
        )

    app.include_router(api_router)
    return app


# ASGI entrypoint
app = create_app()
