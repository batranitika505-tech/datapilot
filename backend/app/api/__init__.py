from fastapi import APIRouter

from app.api.analysis import router as analysis_router
from app.api.auth import router as auth_router
from app.api.automation import router as automation_router
from app.api.connections import router as connections_router
from app.api.context import router as context_router
from app.api.datasets import router as datasets_router
from app.api.documents import router as documents_router
from app.api.evaluation import router as evaluation_router
from app.api.findings import router as findings_router
from app.api.investigations import router as investigations_router
from app.api.nl_sql import router as nl_sql_router
from app.api.queries import router as queries_router
from app.api.rag import router as rag_router
from app.api.semantic import router as semantic_router
from app.api.system import router as system_router

api_router = APIRouter()
api_router.include_router(system_router)
api_router.include_router(auth_router)
api_router.include_router(datasets_router)
api_router.include_router(connections_router)
api_router.include_router(queries_router)
api_router.include_router(context_router)
api_router.include_router(semantic_router)
api_router.include_router(nl_sql_router)
api_router.include_router(investigations_router)
api_router.include_router(documents_router)
api_router.include_router(rag_router)
api_router.include_router(analysis_router)
api_router.include_router(findings_router)
api_router.include_router(automation_router)
api_router.include_router(evaluation_router)

__all__ = [
    "api_router",
    "auth_router",
    "analysis_router",
    "automation_router",
    "evaluation_router",
    "findings_router",
    "system_router",
    "datasets_router",
    "connections_router",
    "queries_router",
    "context_router",
    "semantic_router",
    "nl_sql_router",
    "investigations_router",
    "documents_router",
    "rag_router",
]

