from contextlib import asynccontextmanager
from contextvars import ContextVar
import logging
import re
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api import api_router
from app.database import engine
from app.services.connection_manager import connection_manager
from app.services.query_execution import query_engine_pool
from app.services.security import auth_rate_limiter

logger = logging.getLogger(__name__)
request_id_ctx: ContextVar[str | None] = ContextVar("datapilot_request_id", default=None)
_VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{8,64}$")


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

    @app.middleware("http")
    async def request_correlation_middleware(request: Request, call_next):
        incoming = request.headers.get("X-Request-ID", "").strip()
        req_id = incoming if _VALID_REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        request.state.request_id = req_id
        token = request_id_ctx.set(req_id)
        try:
            response = await call_next(request)
        finally:
            request_id_ctx.reset(token)
        response.headers["X-Request-ID"] = req_id
        return response

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None) or request_id_ctx.get()
        logger.exception("Unhandled server exception [request_id=%s]: %s", req_id or "-", exc)
        headers = {"X-Request-ID": req_id} if req_id else None
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error"},
            headers=headers,
        )

    app.include_router(api_router)
    return app


# ASGI entrypoint
app = create_app()
