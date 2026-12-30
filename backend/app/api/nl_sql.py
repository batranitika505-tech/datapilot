from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import require_analyst_or_admin
from app.database import get_db
from app.llm import LLMProvider
from app.models.auth import User
from app.schemas.nl_sql import NLSQLAskRequest, NLSQLAskResponse
from app.services import nl_sql as nl_sql_service
from app.services.connection import ConnectionNotFoundError
from app.services.nl_sql import NLSQLConfigurationError, NLSQLValidationError

router = APIRouter(
    prefix="/api/nl-sql",
    tags=["NL-to-SQL"],
)


def get_nl_sql_provider() -> LLMProvider | None:
    """FastAPI dependency hook for injecting an LLMProvider in tests."""
    return None


@router.post("/ask", response_model=NLSQLAskResponse)
def ask_nl_sql(
    payload: NLSQLAskRequest,
    db: Session = Depends(get_db),
    provider: LLMProvider | None = Depends(get_nl_sql_provider),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        return nl_sql_service.ask_natural_language_question(
            db,
            request=payload,
            provider=provider,
            owner_id=current_user.id,
        )
    except ConnectionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except NLSQLValidationError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    except NLSQLConfigurationError as exc:
        raise HTTPException(status_code=503, detail=exc.message)
