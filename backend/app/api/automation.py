"""Phase 18 n8n Automation Integration API Router."""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import get_client_ip, get_current_user, require_analyst_or_admin
from app.config import settings
from app.database import get_db
from app.llm import LLMProvider
from app.models.auth import User
from app.models.automation import AutomationCredential, AutomationExecution
from app.schemas.automation import (
    AutomationCredentialCreatedResponse,
    AutomationCredentialCreateRequest,
    AutomationCredentialResponse,
    AutomationDocumentIngestResponse,
    AutomationExecutionListResponse,
    AutomationExecutionResponse,
    AutomationReportResponse,
    DueMonitorListResponse,
    MetricMonitorCreateRequest,
    MetricMonitorResponse,
    MetricMonitorUpdateRequest,
    NotificationOutcomeRequest,
    PollingTimeoutRequest,
    RunMonitorRequest,
    RunMonitorResponse,
)
from app.services import automation as automation_service
from app.services.automation import AutomationError
from app.services.document_ingestion import DocumentServiceError, DocumentValidationError
from app.services.embedding_service import EmbeddingProvider
from app.services.security import (
    RateLimitBackendUnavailableError,
    RateLimitExceededError,
    auth_rate_limiter,
)

router = APIRouter(prefix="/api/automation", tags=["Automation"])


def get_automation_llm_provider() -> LLMProvider | None:
    """Dependency hook for injecting an LLMProvider in automation tests."""
    return None


def get_automation_embedding_provider() -> EmbeddingProvider | None:
    """Dependency hook for injecting an EmbeddingProvider in automation tests."""
    return None


def _extract_machine_token(
    authorization: str | None = Header(default=None),
    x_automation_token: str | None = Header(default=None),
) -> str:
    if x_automation_token and x_automation_token.strip():
        return x_automation_token.strip()
    if authorization and authorization.lower().startswith("bearer "):
        tok = authorization[7:].strip()
        if tok:
            return tok
    raise HTTPException(status_code=401, detail="Automation credential required.")


def _require_machine_credential(required_scopes: list[str]):
    def _dep(
        request: Request,
        token: str = Depends(_extract_machine_token),
        db: Session = Depends(get_db),
    ) -> tuple[User, AutomationCredential]:
        ip = get_client_ip(request)
        try:
            auth_rate_limiter.check(
                f"automation:{ip or 'unknown'}",
                max_attempts=max(settings.AUTH_RATE_LIMIT_MAX_ATTEMPTS, 60),
                window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
            )
        except RateLimitExceededError as exc:
            raise HTTPException(
                status_code=429,
                detail=exc.message,
                headers={"Retry-After": str(exc.retry_after_seconds)},
            )
        except RateLimitBackendUnavailableError as exc:
            raise HTTPException(status_code=503, detail=exc.message)

        try:
            return automation_service.authenticate_automation_token(
                db,
                raw_token=token,
                required_scopes=required_scopes,
                ip_address=ip,
            )
        except AutomationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message)

    return _dep


# ---------------------------------------------------------------------------
# User / UI Management Endpoints (Session + CSRF + RBAC)
# ---------------------------------------------------------------------------


@router.post("/credentials", response_model=AutomationCredentialCreatedResponse, status_code=201)
def create_credential(
    payload: AutomationCredentialCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        cred, raw_token = automation_service.create_automation_credential(
            db,
            owner_id=current_user.id,
            payload=payload,
            ip_address=get_client_ip(request),
        )
        return AutomationCredentialCreatedResponse(
            credential=AutomationCredentialResponse.model_validate(cred),
            plaintext_token=raw_token,
        )
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/credentials", response_model=list[AutomationCredentialResponse])
def list_credentials(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    creds = automation_service.list_automation_credentials(db, owner_id=current_user.id)
    return [AutomationCredentialResponse.model_validate(c) for c in creds]


@router.post("/credentials/{credential_id}/rotate", response_model=AutomationCredentialCreatedResponse)
def rotate_credential(
    credential_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        cred, raw_token = automation_service.rotate_automation_credential(
            db,
            credential_id=credential_id,
            owner_id=current_user.id,
            ip_address=get_client_ip(request),
        )
        return AutomationCredentialCreatedResponse(
            credential=AutomationCredentialResponse.model_validate(cred),
            plaintext_token=raw_token,
        )
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/credentials/{credential_id}/revoke", response_model=AutomationCredentialResponse)
def revoke_credential(
    credential_id: uuid.UUID,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        cred = automation_service.revoke_automation_credential(
            db,
            credential_id=credential_id,
            owner_id=current_user.id,
            ip_address=get_client_ip(request),
        )
        return AutomationCredentialResponse.model_validate(cred)
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/monitors", response_model=MetricMonitorResponse, status_code=201)
def create_monitor(
    payload: MetricMonitorCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        mon = automation_service.create_metric_monitor(
            db,
            owner_id=current_user.id,
            payload=payload,
        )
        return MetricMonitorResponse.model_validate(mon)
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/monitors", response_model=list[MetricMonitorResponse])
def list_monitors(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    mons = automation_service.list_metric_monitors(db, owner_id=current_user.id)
    return [MetricMonitorResponse.model_validate(m) for m in mons]


@router.patch("/monitors/{monitor_id}", response_model=MetricMonitorResponse)
def update_monitor(
    monitor_id: uuid.UUID,
    payload: MetricMonitorUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        mon = automation_service.update_metric_monitor(
            db,
            monitor_id=monitor_id,
            owner_id=current_user.id,
            payload=payload,
        )
        return MetricMonitorResponse.model_validate(mon)
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.delete("/monitors/{monitor_id}", status_code=204)
def delete_monitor(
    monitor_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_analyst_or_admin),
):
    try:
        automation_service.delete_metric_monitor(
            db,
            monitor_id=monitor_id,
            owner_id=current_user.id,
        )
        return Response(status_code=204)
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get("/executions", response_model=AutomationExecutionListResponse)
def list_executions(
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    items, total = automation_service.list_automation_executions(
        db,
        owner_id=current_user.id,
        status=status,
        limit=limit,
        offset=offset,
    )
    return AutomationExecutionListResponse(
        items=[AutomationExecutionResponse.model_validate(x) for x in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/executions/{execution_id}", response_model=AutomationExecutionResponse)
def get_execution(
    execution_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rec = db.get(AutomationExecution, execution_id)
    if rec is None or rec.owner_id != current_user.id:
        raise HTTPException(status_code=404, detail="Automation execution not found.")
    return AutomationExecutionResponse.model_validate(rec)


# ---------------------------------------------------------------------------
# Machine-to-Machine Endpoints (n8n -> DataPilot)
# ---------------------------------------------------------------------------


@router.get("/monitors/due", response_model=DueMonitorListResponse)
def list_due_monitors(
    auth: tuple[User, AutomationCredential] = Depends(
        _require_machine_credential(["automation:execute", "investigations:create"])
    ),
    db: Session = Depends(get_db),
):
    user, _ = auth
    checked_at, items = automation_service.get_due_metric_monitors(db, owner_id=user.id)
    return DueMonitorListResponse(checked_at_utc=checked_at, items=items)


@router.post("/run-monitor/{monitor_id}", response_model=RunMonitorResponse)
def run_monitor(
    monitor_id: uuid.UUID,
    payload: RunMonitorRequest = RunMonitorRequest(),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: tuple[User, AutomationCredential] = Depends(
        _require_machine_credential(["automation:execute", "investigations:create"])
    ),
    db: Session = Depends(get_db),
    llm_provider: LLMProvider | None = Depends(get_automation_llm_provider),
    embedding_provider: EmbeddingProvider | None = Depends(get_automation_embedding_provider),
):
    user, cred = auth
    try:
        return automation_service.run_metric_monitor(
            db,
            monitor_id=monitor_id,
            owner_id=user.id,
            credential_id=cred.id,
            payload=payload,
            idempotency_key=idempotency_key,
            llm_provider=llm_provider,
            embedding_provider=embedding_provider,
        )
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.get(
    "/investigations/{investigation_id}/report",
    response_model=AutomationReportResponse,
)
def get_investigation_report(
    investigation_id: uuid.UUID,
    auth: tuple[User, AutomationCredential] = Depends(
        _require_machine_credential(["investigations:read", "reports:read"])
    ),
    db: Session = Depends(get_db),
):
    user, _ = auth
    try:
        return automation_service.get_automation_investigation_report(
            db,
            investigation_id=investigation_id,
            owner_id=user.id,
        )
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/documents", response_model=AutomationDocumentIngestResponse, status_code=201)
def ingest_document_via_automation(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    auth: tuple[User, AutomationCredential] = Depends(
        _require_machine_credential(["documents:create"])
    ),
    db: Session = Depends(get_db),
    embedding_provider: EmbeddingProvider | None = Depends(get_automation_embedding_provider),
):
    user, cred = auth
    try:
        return automation_service.ingest_automation_document(
            db,
            upload_file=file,
            title=title,
            owner_id=user.id,
            credential_id=cred.id,
            idempotency_key=idempotency_key,
            embedding_provider=embedding_provider,
        )
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    except DocumentValidationError as exc:
        status_code = 413 if exc.category == "file_too_large" else 400
        raise HTTPException(status_code=status_code, detail=exc.message)
    except DocumentServiceError as exc:
        raise HTTPException(status_code=500, detail=exc.message)
    finally:
        file.file.close()


@router.post("/executions/{execution_id}/notification", response_model=AutomationExecutionResponse)
def record_notification_outcome(
    execution_id: uuid.UUID,
    payload: NotificationOutcomeRequest,
    auth: tuple[User, AutomationCredential] = Depends(
        _require_machine_credential(["automation:execute"])
    ),
    db: Session = Depends(get_db),
):
    user, _ = auth
    try:
        rec = automation_service.record_notification_outcome(
            db,
            execution_id=execution_id,
            owner_id=user.id,
            payload=payload,
        )
        return AutomationExecutionResponse.model_validate(rec)
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/executions/{execution_id}/polling-timeout", response_model=AutomationExecutionResponse)
def record_polling_timeout_endpoint(
    execution_id: uuid.UUID,
    payload: PollingTimeoutRequest,
    auth: tuple[User, AutomationCredential] = Depends(
        _require_machine_credential(["automation:execute"])
    ),
    db: Session = Depends(get_db),
):
    user, _ = auth
    try:
        rec = automation_service.record_polling_timeout(
            db,
            execution_id=execution_id,
            owner_id=user.id,
            payload=payload,
        )
        return AutomationExecutionResponse.model_validate(rec)
    except AutomationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/failures", response_model=AutomationExecutionResponse, status_code=201)
def record_external_workflow_failure(
    workflow_name: str = Form(default="external_n8n_workflow"),
    error_category: str = Form(default="workflow_failure"),
    error_message: str = Form(default="Workflow execution failed"),
    correlation_id: str | None = Form(default=None),
    n8n_execution_id: str | None = Form(default=None),
    auth: tuple[User, AutomationCredential] = Depends(
        _require_machine_credential(["automation:execute"])
    ),
    db: Session = Depends(get_db),
):
    user, cred = auth
    now = datetime.now(timezone.utc)
    rec = AutomationExecution(
        owner_id=user.id,
        credential_id=cred.id,
        workflow_name=workflow_name[:160],
        n8n_execution_id=n8n_execution_id[:120] if n8n_execution_id else None,
        trigger_type="webhook",
        correlation_id=(correlation_id or f"fail_{uuid.uuid4().hex[:16]}")[:64],
        status="failed",
        notification_status="delivered",
        error_category=error_category[:64],
        error_message=error_message[:500],
        started_at=now,
        completed_at=now,
        duration_ms=0,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return AutomationExecutionResponse.model_validate(rec)
