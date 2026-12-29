from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.documents import get_doc_embedding_provider, get_doc_llm_provider
from app.database import get_db
from app.llm import LLMProvider
from app.schemas.rag import RAGAskRequest, RAGAskResponse
from app.services import rag_service
from app.services.embedding_service import EmbeddingProvider

router = APIRouter(
    prefix="/api/rag",
    tags=["RAG"],
)


@router.post("/ask", response_model=RAGAskResponse)
def ask_rag(
    payload: RAGAskRequest,
    db: Session = Depends(get_db),
    embedding_provider: EmbeddingProvider | None = Depends(get_doc_embedding_provider),
    llm_provider: LLMProvider | None = Depends(get_doc_llm_provider),
):
    return rag_service.ask_documents(
        db,
        request=payload,
        embedding_provider=embedding_provider,
        llm_provider=llm_provider,
    )
