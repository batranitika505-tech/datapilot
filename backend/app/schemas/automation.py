from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

ALLOWED_AUTOMATION_SCOPES = (
    "investigations:create",
    "investigations:read",
    "documents:create",
    "documents:read",
    "reports:read",
    "automation:execute",
)

AutomationScope = Literal[
    "investigations:create",
    "investigations:read",
    "documents:create",
    "documents:read",
    "reports:read",
    "automation:execute",
]


class AutomationCredentialCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    scopes: list[AutomationScope] = Field(
        default_factory=lambda: [
            "automation:execute",
            "investigations:create",
            "investigations:read",
            "reports:read",
            "documents:create",
            "documents:read",
        ]
    )
    expires_in_days: int | None = Field(default=90, ge=1, le=365)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Credential name must not be empty.")
        return cleaned

    @field_validator("scopes")
    @classmethod
    def _non_empty_scopes(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("At least one scope must be specified.")
        return list(dict.fromkeys(v))


class AutomationCredentialResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    name: str
    key_prefix: str
    scopes_json: list[str]
    is_active: bool
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None
    last_used_ip: str | None = None
    created_at: datetime


class AutomationCredentialCreatedResponse(BaseModel):
    credential: AutomationCredentialResponse
    plaintext_token: str


class MetricMonitorCreateRequest(BaseModel):
    connection_id: uuid.UUID
    name: str = Field(..., min_length=1, max_length=160)
    metric_name: str = Field(..., min_length=1, max_length=120)
    schema_name: str = Field(default="public", min_length=1, max_length=120)
    table_name: str = Field(..., min_length=1, max_length=120)
    value_column: str = Field(..., min_length=1, max_length=120)
    time_column: str | None = Field(default=None, max_length=120)
    aggregation: Literal["avg", "sum", "count", "min", "max"] = "avg"
    window_days: int = Field(default=7, ge=1, le=365)
    baseline_days: int = Field(default=30, ge=1, le=730)
    comparison_method: Literal["upper_threshold", "lower_threshold", "pct_change"] = "upper_threshold"
    threshold_value: float
    direction: Literal["above", "below", "abs"] = "above"
    min_samples: int = Field(default=1, ge=1, le=100000)
    question_template: str = Field(..., min_length=5, max_length=1000)
    schedule_cron: str = Field(default="0 8 * * *", min_length=5, max_length=120)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    notification_webhook_url: str | None = Field(default=None, max_length=1000)
    is_enabled: bool = True


class MetricMonitorUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    threshold_value: float | None = None
    window_days: int | None = Field(default=None, ge=1, le=365)
    baseline_days: int | None = Field(default=None, ge=1, le=730)
    min_samples: int | None = Field(default=None, ge=1, le=100000)
    question_template: str | None = Field(default=None, min_length=5, max_length=1000)
    schedule_cron: str | None = Field(default=None, min_length=5, max_length=120)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    notification_webhook_url: str | None = Field(default=None, max_length=1000)
    is_enabled: bool | None = None


class MetricMonitorResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    connection_id: uuid.UUID
    name: str
    metric_name: str
    schema_name: str
    table_name: str
    value_column: str
    time_column: str | None = None
    aggregation: str
    window_days: int
    baseline_days: int
    comparison_method: str
    threshold_value: float
    direction: str
    min_samples: int
    question_template: str
    schedule_cron: str
    timezone: str
    notification_webhook_url: str | None = None
    is_enabled: bool
    last_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class RunMonitorRequest(BaseModel):
    workflow_name: str = Field(default="scheduled_metric_investigation", min_length=1, max_length=160)
    n8n_execution_id: str | None = Field(default=None, max_length=120)
    trigger_type: Literal["schedule", "webhook", "manual"] = "schedule"
    correlation_id: str | None = Field(default=None, max_length=64)


class RunMonitorResponse(BaseModel):
    execution_id: uuid.UUID
    monitor_id: uuid.UUID
    correlation_id: str
    status: str
    anomaly_detected: bool
    observed_value: float | None = None
    baseline_value: float | None = None
    threshold_value: float
    sample_count: int = 0
    comparison_method: str
    investigation_id: uuid.UUID | None = None
    investigation_status: str | None = None
    verification_status: str | None = None
    idempotent_replay: bool = False
    notification_webhook_url: str | None = None
    evaluation_summary: dict[str, Any] = Field(default_factory=dict)


class AutomationExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID
    credential_id: uuid.UUID | None = None
    monitor_id: uuid.UUID | None = None
    workflow_name: str
    n8n_execution_id: str | None = None
    trigger_type: str
    idempotency_key: str | None = None
    correlation_id: str
    status: str
    anomaly_detected: bool | None = None
    observed_value: float | None = None
    baseline_value: float | None = None
    threshold_value: float | None = None
    evaluation_summary_json: dict[str, Any] | None = None
    investigation_id: uuid.UUID | None = None
    document_id: uuid.UUID | None = None
    notification_status: str
    error_category: str | None = None
    error_message: str | None = None
    retry_count: int
    started_at: datetime
    completed_at: datetime | None = None
    duration_ms: int | None = None


class AutomationExecutionListResponse(BaseModel):
    items: list[AutomationExecutionResponse]
    total: int
    limit: int
    offset: int


class AutomationReportResponse(BaseModel):
    investigation_id: uuid.UUID
    status: str
    is_terminal: bool
    question: str
    summary: str | None = None
    verification_status: str | None = None
    findings: list[dict[str, Any]] = Field(default_factory=list)
    evidence_count: int = 0
    limitations: list[str] = Field(default_factory=list)
    report_path: str


class NotificationOutcomeRequest(BaseModel):
    notification_status: Literal["delivered", "failed"]
    retry_count: int = Field(default=0, ge=0, le=50)
    error_category: str | None = Field(default=None, max_length=64)
    error_message: str | None = Field(default=None, max_length=500)


class AutomationDocumentIngestResponse(BaseModel):
    execution_id: uuid.UUID
    correlation_id: str
    status: str
    document_id: uuid.UUID
    filename: str
    chunk_count: int
    idempotent_replay: bool = False


class DueMonitorItem(BaseModel):
    monitor_id: uuid.UUID
    name: str
    metric_name: str
    schedule_cron: str
    timezone: str
    idempotency_key: str
    notification_webhook_url: str | None = None


class DueMonitorListResponse(BaseModel):
    checked_at_utc: datetime
    items: list[DueMonitorItem]


class PollingTimeoutRequest(BaseModel):
    poll_attempts: int = Field(default=1, ge=1, le=500)
    elapsed_seconds: int = Field(default=0, ge=0, le=86400)
    error_message: str = Field(
        default="Investigation polling exceeded maximum attempts or timeout.",
        max_length=500,
    )
