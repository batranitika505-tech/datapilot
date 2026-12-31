"""Phase 18 n8n Automation Integration Service."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import socket
from typing import Any
from urllib.parse import urlparse
import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import settings
from app.models.auth import User
from app.models.automation import (
    AutomationCredential,
    AutomationExecution,
    AutomationIdempotencyKey,
    MetricMonitor,
)
from app.models.evidence_verification import EvidenceRecord, Finding, VerificationRun
from app.models.investigation import Investigation
from app.models.schema_metadata import DiscoveredColumn, DiscoveredSchema, DiscoveredTable
from app.schemas.automation import (
    ALLOWED_AUTOMATION_SCOPES,
    AutomationCredentialCreateRequest,
    AutomationDocumentIngestResponse,
    AutomationReportResponse,
    DueMonitorItem,
    MetricMonitorCreateRequest,
    MetricMonitorUpdateRequest,
    NotificationOutcomeRequest,
    PollingTimeoutRequest,
    RunMonitorRequest,
    RunMonitorResponse,
)
from app.schemas.orchestration import OrchestrateInvestigationRequest
from app.services.connection import get_connection
from app.services.document_ingestion import upload_and_ingest_document
from app.services.embedding_service import EmbeddingProvider
from app.services.investigation_executor import orchestrate_investigation
from app.services.query_execution import (
    QueryConfigurationError,
    QueryExecutionError,
    execute_query,
)
from app.services.security import record_audit_event

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,119}$")
_TERMINAL_INVESTIGATION_STATUSES = frozenset(
    {"completed", "partial", "failed", "blocked", "unanswerable"}
)
_AGG_SQL = {
    "avg": "AVG",
    "sum": "SUM",
    "count": "COUNT",
    "min": "MIN",
    "max": "MAX",
}
logger = logging.getLogger(__name__)


class AutomationError(Exception):
    def __init__(self, status_code: int, category: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.category = category
        self.message = message


def _hash_automation_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _generate_automation_token() -> tuple[str, str, str]:
    raw = f"dp_auto_{secrets.token_urlsafe(32)}"
    return raw, raw[:14], _hash_automation_token(raw)


def _quote_ident(name: str, label: str) -> str:
    cleaned = (name or "").strip()
    if not _IDENT_RE.match(cleaned):
        raise AutomationError(400, "invalid_identifier", f"Invalid SQL identifier for {label}.")
    return f'"{cleaned}"'


def _validate_webhook_url(url: str | None) -> str | None:
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise AutomationError(400, "invalid_webhook_url", "Webhook URL must be a valid HTTP(S) URL.")
    if parsed.username or parsed.password:
        raise AutomationError(400, "invalid_webhook_url", "Webhook URL must not contain embedded credentials.")

    allow_local = settings.AUTOMATION_ALLOW_LOCALHOST_WEBHOOKS or settings.APP_ENV in {
        "development",
        "test",
    }
    host = parsed.hostname.lower()
    if not allow_local:
        if host in {"localhost", "127.0.0.1", "::1", "host.docker.internal"} or host.endswith(".local"):
            raise AutomationError(
                400,
                "ssrf_blocked",
                "Localhost or internal hostnames are not permitted for webhook URLs in production.",
            )
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                ip = ipaddress.ip_address(info[4][0])
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                    raise AutomationError(
                        400,
                        "ssrf_blocked",
                        "Private or link-local IP addresses are not permitted for webhook URLs.",
                    )
        except socket.gaierror:
            raise AutomationError(400, "invalid_webhook_url", "Webhook hostname could not be resolved.")
    return cleaned


def _canonical_request_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# ---------------------------------------------------------------------------
# Machine Credential Management & Authentication
# ---------------------------------------------------------------------------


def create_automation_credential(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: AutomationCredentialCreateRequest,
    ip_address: str | None = None,
) -> tuple[AutomationCredential, str]:
    invalid_scopes = [s for s in payload.scopes if s not in ALLOWED_AUTOMATION_SCOPES]
    if invalid_scopes:
        raise AutomationError(400, "invalid_scope", f"Unsupported scope(s): {', '.join(invalid_scopes)}")

    raw_token, key_prefix, token_hash = _generate_automation_token()
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days)
        if payload.expires_in_days is not None
        else None
    )
    cred = AutomationCredential(
        owner_id=owner_id,
        name=payload.name,
        key_prefix=key_prefix,
        token_hash=token_hash,
        scopes_json=list(payload.scopes),
        is_active=True,
        expires_at=expires_at,
    )
    db.add(cred)
    db.flush()
    record_audit_event(
        db,
        event_type="automation_credential_created",
        actor_user_id=owner_id,
        target_user_id=owner_id,
        resource_type="automation_credential",
        resource_id=str(cred.id),
        success=True,
        detail=f"prefix={key_prefix} scopes={','.join(payload.scopes)}",
        ip_address=ip_address,
        commit=False,
    )
    db.commit()
    db.refresh(cred)
    return cred, raw_token


def list_automation_credentials(db: Session, *, owner_id: uuid.UUID) -> list[AutomationCredential]:
    stmt = (
        select(AutomationCredential)
        .where(AutomationCredential.owner_id == owner_id)
        .order_by(AutomationCredential.created_at.desc())
    )
    return list(db.execute(stmt).scalars().all())


def revoke_automation_credential(
    db: Session,
    *,
    credential_id: uuid.UUID,
    owner_id: uuid.UUID,
    ip_address: str | None = None,
) -> AutomationCredential:
    cred = db.get(AutomationCredential, credential_id)
    if cred is None or cred.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Automation credential not found.")
    now = datetime.now(timezone.utc)
    cred.is_active = False
    cred.revoked_at = now
    record_audit_event(
        db,
        event_type="automation_credential_revoked",
        actor_user_id=owner_id,
        resource_type="automation_credential",
        resource_id=str(cred.id),
        success=True,
        ip_address=ip_address,
        commit=False,
    )
    db.commit()
    db.refresh(cred)
    return cred


def rotate_automation_credential(
    db: Session,
    *,
    credential_id: uuid.UUID,
    owner_id: uuid.UUID,
    ip_address: str | None = None,
) -> tuple[AutomationCredential, str]:
    cred = db.get(AutomationCredential, credential_id)
    if cred is None or cred.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Automation credential not found.")
    if cred.revoked_at is not None or not cred.is_active:
        raise AutomationError(400, "credential_revoked", "Cannot rotate a revoked credential.")

    raw_token, key_prefix, token_hash = _generate_automation_token()
    cred.key_prefix = key_prefix
    cred.token_hash = token_hash
    record_audit_event(
        db,
        event_type="automation_credential_rotated",
        actor_user_id=owner_id,
        resource_type="automation_credential",
        resource_id=str(cred.id),
        success=True,
        detail=f"new_prefix={key_prefix}",
        ip_address=ip_address,
        commit=False,
    )
    db.commit()
    db.refresh(cred)
    return cred, raw_token


def authenticate_automation_token(
    db: Session,
    *,
    raw_token: str,
    required_scopes: list[str],
    ip_address: str | None = None,
) -> tuple[User, AutomationCredential]:
    if not raw_token or not raw_token.startswith("dp_auto_"):
        raise AutomationError(401, "invalid_credential", "Invalid automation credential.")

    candidate_hash = _hash_automation_token(raw_token.strip())
    cred = db.execute(
        select(AutomationCredential).where(AutomationCredential.token_hash == candidate_hash)
    ).scalar_one_or_none()
    if cred is None or not hmac.compare_digest(cred.token_hash, candidate_hash):
        record_audit_event(
            db,
            event_type="automation_auth_failed",
            resource_type="automation_credential",
            success=False,
            detail="Unknown automation token",
            ip_address=ip_address,
        )
        raise AutomationError(401, "invalid_credential", "Invalid automation credential.")

    now = datetime.now(timezone.utc)
    if not cred.is_active or cred.revoked_at is not None:
        record_audit_event(
            db,
            event_type="automation_auth_failed",
            actor_user_id=cred.owner_id,
            resource_type="automation_credential",
            resource_id=str(cred.id),
            success=False,
            detail="Credential revoked or inactive",
            ip_address=ip_address,
        )
        raise AutomationError(401, "revoked_credential", "Automation credential has been revoked.")

    if cred.expires_at is not None:
        exp = cred.expires_at if cred.expires_at.tzinfo else cred.expires_at.replace(tzinfo=timezone.utc)
        if exp <= now:
            record_audit_event(
                db,
                event_type="automation_auth_failed",
                actor_user_id=cred.owner_id,
                resource_type="automation_credential",
                resource_id=str(cred.id),
                success=False,
                detail="Credential expired",
                ip_address=ip_address,
            )
            raise AutomationError(401, "expired_credential", "Automation credential has expired.")

    user = db.get(User, cred.owner_id)
    if user is None or not user.is_active or user.role not in ("admin", "analyst"):
        raise AutomationError(403, "forbidden", "Credential owner is inactive or lacks automation permissions.")

    granted = set(cred.scopes_json or [])
    missing = [s for s in required_scopes if s not in granted]
    if missing:
        record_audit_event(
            db,
            event_type="automation_scope_denied",
            actor_user_id=cred.owner_id,
            resource_type="automation_credential",
            resource_id=str(cred.id),
            success=False,
            detail=f"Missing scope(s): {','.join(missing)}",
            ip_address=ip_address,
        )
        raise AutomationError(
            403,
            "insufficient_scope",
            f"Missing required automation scope(s): {', '.join(missing)}.",
        )

    cred.last_used_at = now
    cred.last_used_ip = ip_address
    db.commit()
    return user, cred


# ---------------------------------------------------------------------------
# Metric Monitors
# ---------------------------------------------------------------------------


def _validate_monitor_target(
    db: Session,
    *,
    owner_id: uuid.UUID,
    connection_id: uuid.UUID,
    schema_name: str,
    table_name: str,
    value_column: str,
    time_column: str | None,
) -> None:
    get_connection(db, connection_id, owner_id=owner_id)
    _quote_ident(schema_name, "schema_name")
    _quote_ident(table_name, "table_name")
    _quote_ident(value_column, "value_column")
    if time_column:
        _quote_ident(time_column, "time_column")

    # If schema discovery has been run for this connection, enforce strict existence checks
    has_discovered = db.execute(
        select(DiscoveredSchema.id).where(DiscoveredSchema.connection_id == connection_id).limit(1)
    ).scalar_one_or_none()
    if has_discovered is not None:
        table_row = db.execute(
            select(DiscoveredTable)
            .join(DiscoveredSchema, DiscoveredTable.schema_id == DiscoveredSchema.id)
            .where(
                DiscoveredSchema.connection_id == connection_id,
                DiscoveredSchema.schema_name == schema_name,
                DiscoveredTable.table_name == table_name,
            )
        ).scalar_one_or_none()
        if table_row is None:
            raise AutomationError(
                400,
                "invalid_metric",
                f"Table '{schema_name}.{table_name}' was not found in discovered schema for this connection.",
            )
        cols = {
            c.column_name
            for c in db.execute(
                select(DiscoveredColumn).where(DiscoveredColumn.table_id == table_row.id)
            ).scalars().all()
        }
        if value_column not in cols:
            raise AutomationError(400, "invalid_metric", f"Column '{value_column}' not found in '{schema_name}.{table_name}'.")
        if time_column and time_column not in cols:
            raise AutomationError(400, "invalid_metric", f"Time column '{time_column}' not found in '{schema_name}.{table_name}'.")


def _parse_cron_field(expr: str, min_val: int, max_val: int, field_name: str) -> set[int]:
    values: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            raise AutomationError(400, "invalid_schedule", f"Empty segment in cron {field_name} field.")
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            if not step_str.isdigit() or int(step_str) < 1:
                raise AutomationError(400, "invalid_schedule", f"Invalid cron step in {field_name}: '{part}'.")
            step = int(step_str)
        else:
            base = part

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            s_str, e_str = base.split("-", 1)
            if not s_str.isdigit() or not e_str.isdigit():
                raise AutomationError(400, "invalid_schedule", f"Invalid cron range in {field_name}: '{part}'.")
            start, end = int(s_str), int(e_str)
        elif base.isdigit():
            val = int(base)
            start, end = (val, max_val) if "/" in part else (val, val)
        else:
            raise AutomationError(400, "invalid_schedule", f"Invalid cron token in {field_name}: '{part}'.")

        if start < min_val or end > max_val or start > end:
            raise AutomationError(400, "invalid_schedule", f"Cron {field_name} out of range [{min_val}..{max_val}].")
        values.update(range(start, end + 1, step))
    return values


def _validate_cron_and_timezone(schedule_cron: str, tz_name: str) -> tuple[str, str]:
    cleaned_cron = " ".join((schedule_cron or "").split())
    parts = cleaned_cron.split(" ")
    if len(parts) != 5:
        raise AutomationError(
            400,
            "invalid_schedule",
            "schedule_cron must be a standard 5-field cron expression (minute hour dom month dow).",
        )
    _parse_cron_field(parts[0], 0, 59, "minute")
    _parse_cron_field(parts[1], 0, 23, "hour")
    _parse_cron_field(parts[2], 1, 31, "day_of_month")
    _parse_cron_field(parts[3], 1, 12, "month")
    _parse_cron_field(parts[4], 0, 7, "day_of_week")

    cleaned_tz = (tz_name or "UTC").strip()
    try:
        ZoneInfo(cleaned_tz)
    except ZoneInfoNotFoundError as exc:
        raise AutomationError(400, "invalid_timezone", f"Unknown IANA timezone '{cleaned_tz}'.") from exc
    return cleaned_cron, cleaned_tz


def cron_matches_datetime(schedule_cron: str, dt_utc: datetime, tz_name: str) -> bool:
    tz = ZoneInfo(tz_name)
    local_dt = dt_utc.astimezone(tz)
    parts = schedule_cron.split(" ")
    if len(parts) != 5:
        return False
    mins = _parse_cron_field(parts[0], 0, 59, "minute")
    hours = _parse_cron_field(parts[1], 0, 23, "hour")
    doms = _parse_cron_field(parts[2], 1, 31, "day_of_month")
    months = _parse_cron_field(parts[3], 1, 12, "month")
    dows = _parse_cron_field(parts[4], 0, 7, "day_of_week")
    if 7 in dows:
        dows.add(0)  # Normalize Sunday=7 -> 0
    py_dow = (local_dt.weekday() + 1) % 7  # Python Mon=0..Sun=6 -> Cron Sun=0..Sat=6
    dom_restricted = parts[2] != "*"
    dow_restricted = parts[4] != "*"
    dom_match = local_dt.day in doms
    dow_match = py_dow in dows
    # Standard Vixie cron: if BOTH DOM and DOW are restricted, match either (OR);
    # otherwise match both (AND).
    day_match = (dom_match or dow_match) if (dom_restricted and dow_restricted) else (dom_match and dow_match)
    return (
        local_dt.minute in mins
        and local_dt.hour in hours
        and local_dt.month in months
        and day_match
    )


def create_metric_monitor(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: MetricMonitorCreateRequest,
) -> MetricMonitor:
    _validate_monitor_target(
        db,
        owner_id=owner_id,
        connection_id=payload.connection_id,
        schema_name=payload.schema_name,
        table_name=payload.table_name,
        value_column=payload.value_column,
        time_column=payload.time_column,
    )
    webhook_url = _validate_webhook_url(payload.notification_webhook_url)
    clean_cron, clean_tz = _validate_cron_and_timezone(payload.schedule_cron, payload.timezone)
    monitor = MetricMonitor(
        owner_id=owner_id,
        connection_id=payload.connection_id,
        name=payload.name.strip(),
        metric_name=payload.metric_name.strip(),
        schema_name=payload.schema_name.strip(),
        table_name=payload.table_name.strip(),
        value_column=payload.value_column.strip(),
        time_column=payload.time_column.strip() if payload.time_column else None,
        aggregation=payload.aggregation,
        window_days=payload.window_days,
        baseline_days=payload.baseline_days,
        comparison_method=payload.comparison_method,
        threshold_value=payload.threshold_value,
        direction=payload.direction,
        min_samples=payload.min_samples,
        question_template=payload.question_template.strip(),
        schedule_cron=clean_cron,
        timezone=clean_tz,
        notification_webhook_url=webhook_url,
        is_enabled=payload.is_enabled,
    )
    db.add(monitor)
    db.commit()
    db.refresh(monitor)
    return monitor


def list_metric_monitors(db: Session, *, owner_id: uuid.UUID) -> list[MetricMonitor]:
    stmt = (
        select(MetricMonitor)
        .where(MetricMonitor.owner_id == owner_id)
        .order_by(MetricMonitor.created_at.desc())
    )
    return list(db.execute(stmt).scalars().all())


def update_metric_monitor(
    db: Session,
    *,
    monitor_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: MetricMonitorUpdateRequest,
) -> MetricMonitor:
    monitor = db.get(MetricMonitor, monitor_id)
    if monitor is None or monitor.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Metric monitor not found.")
    data = payload.model_dump(exclude_unset=True)
    if "notification_webhook_url" in data:
        data["notification_webhook_url"] = _validate_webhook_url(data["notification_webhook_url"])
    if "schedule_cron" in data or "timezone" in data:
        next_cron = data.get("schedule_cron", monitor.schedule_cron)
        next_tz = data.get("timezone", monitor.timezone)
        clean_cron, clean_tz = _validate_cron_and_timezone(next_cron, next_tz)
        data["schedule_cron"] = clean_cron
        data["timezone"] = clean_tz
    for k, v in data.items():
        setattr(monitor, k, v.strip() if isinstance(v, str) else v)
    db.commit()
    db.refresh(monitor)
    return monitor


def get_due_metric_monitors(
    db: Session,
    *,
    owner_id: uuid.UUID,
    now_utc: datetime | None = None,
) -> tuple[datetime, list[DueMonitorItem]]:
    ref_utc = (now_utc or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    monitors = db.execute(
        select(MetricMonitor)
        .where(
            MetricMonitor.owner_id == owner_id,
            MetricMonitor.is_enabled.is_(True),
        )
        .order_by(MetricMonitor.created_at.asc())
    ).scalars().all()

    due: list[DueMonitorItem] = []
    for m in monitors:
        if not cron_matches_datetime(m.schedule_cron, ref_utc, m.timezone):
            continue
        if m.last_run_at is not None:
            last_min = m.last_run_at.astimezone(timezone.utc).replace(second=0, microsecond=0)
            if last_min >= ref_utc:
                continue
        window_tag = ref_utc.astimezone(ZoneInfo(m.timezone)).strftime("%Y%m%dT%H%M")
        due.append(
            DueMonitorItem(
                monitor_id=m.id,
                name=m.name,
                metric_name=m.metric_name,
                schedule_cron=m.schedule_cron,
                timezone=m.timezone,
                idempotency_key=f"sched:{m.id}:{window_tag}",
                notification_webhook_url=m.notification_webhook_url,
            )
        )
    return ref_utc, due


def delete_metric_monitor(
    db: Session,
    *,
    monitor_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> None:
    monitor = db.get(MetricMonitor, monitor_id)
    if monitor is None or monitor.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Metric monitor not found.")
    db.delete(monitor)
    db.commit()


# ---------------------------------------------------------------------------
# Durable Idempotency
# ---------------------------------------------------------------------------


def claim_idempotency(
    db: Session,
    *,
    owner_id: uuid.UUID,
    operation: str,
    idempotency_key: str | None,
    request_payload: dict[str, Any],
) -> tuple[str | None, dict[str, Any] | None]:
    """Atomically reserve an idempotency key in PostgreSQL or return a completed replay."""
    if not idempotency_key or not idempotency_key.strip():
        return None, None
    clean_key = idempotency_key.strip()[:160]
    req_hash = _canonical_request_hash(request_payload)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(hours=settings.AUTOMATION_IDEMPOTENCY_TTL_HOURS)
    stale_cutoff = now - timedelta(seconds=settings.AUTOMATION_POLL_TIMEOUT_SECONDS + 30)

    ins = (
        pg_insert(AutomationIdempotencyKey)
        .values(
            id=uuid.uuid4(),
            owner_id=owner_id,
            operation=operation,
            idempotency_key=clean_key,
            request_hash=req_hash,
            status="in_progress",
            response_status=0,
            response_body_json={},
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(
            index_elements=["owner_id", "operation", "idempotency_key"]
        )
        .returning(AutomationIdempotencyKey.id)
    )
    claimed_id = db.execute(ins).scalar_one_or_none()
    if claimed_id is not None:
        db.commit()
        return req_hash, None

    # Conflict: lock existing row with FOR UPDATE so concurrent callers serialize safely
    existing = db.execute(
        select(AutomationIdempotencyKey)
        .where(
            AutomationIdempotencyKey.owner_id == owner_id,
            AutomationIdempotencyKey.operation == operation,
            AutomationIdempotencyKey.idempotency_key == clean_key,
        )
        .with_for_update()
    ).scalar_one_or_none()

    if existing is None:
        db.rollback()
        return claim_idempotency(
            db,
            owner_id=owner_id,
            operation=operation,
            idempotency_key=clean_key,
            request_payload=request_payload,
        )

    exp = existing.expires_at if existing.expires_at.tzinfo else existing.expires_at.replace(tzinfo=timezone.utc)
    upd = existing.updated_at if existing.updated_at.tzinfo else existing.updated_at.replace(tzinfo=timezone.utc)

    # Reclaim expired keys or stale crashed in-progress claims
    if exp <= now or (existing.status == "in_progress" and upd <= stale_cutoff):
        existing.request_hash = req_hash
        existing.status = "in_progress"
        existing.response_status = 0
        existing.response_body_json = {}
        existing.expires_at = expires_at
        existing.updated_at = now
        db.commit()
        return req_hash, None

    if existing.request_hash != req_hash:
        db.rollback()
        raise AutomationError(
            409,
            "idempotency_conflict",
            "Idempotency-Key was already used with a different request payload.",
        )

    if existing.status == "completed":
        replayed = dict(existing.response_body_json)
        replayed["idempotent_replay"] = True
        db.rollback()
        return req_hash, replayed

    db.rollback()
    raise AutomationError(
        409,
        "idempotency_in_progress",
        "A request with this Idempotency-Key is currently in progress.",
    )


def heartbeat_idempotency(
    db: Session,
    *,
    owner_id: uuid.UUID,
    operation: str,
    idempotency_key: str | None,
) -> None:
    """Refresh lease timestamp so a long-running legitimate operation is never stolen."""
    if not idempotency_key or not idempotency_key.strip():
        return
    clean_key = idempotency_key.strip()[:160]
    existing = db.execute(
        select(AutomationIdempotencyKey)
        .where(
            AutomationIdempotencyKey.owner_id == owner_id,
            AutomationIdempotencyKey.operation == operation,
            AutomationIdempotencyKey.idempotency_key == clean_key,
            AutomationIdempotencyKey.status == "in_progress",
        )
        .with_for_update()
    ).scalar_one_or_none()
    if existing is not None:
        existing.updated_at = datetime.now(timezone.utc)
        db.commit()


def _recover_existing_monitor_execution(
    db: Session,
    *,
    owner_id: uuid.UUID,
    idempotency_key: str | None,
) -> RunMonitorResponse | None:
    """Before re-running after a stale claim, reuse any already-persisted execution/investigation."""
    if not idempotency_key or not idempotency_key.strip():
        return None
    existing_exec = db.execute(
        select(AutomationExecution)
        .where(
            AutomationExecution.owner_id == owner_id,
            AutomationExecution.idempotency_key == idempotency_key.strip()[:160],
            AutomationExecution.monitor_id.is_not(None),
        )
        .order_by(AutomationExecution.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if existing_exec is None:
        return None
    if existing_exec.status == "investigation_running" and existing_exec.investigation_id is None:
        # Check if still within a reasonable active window
        started = (
            existing_exec.started_at
            if existing_exec.started_at.tzinfo
            else existing_exec.started_at.replace(tzinfo=timezone.utc)
        )
        if (datetime.now(timezone.utc) - started).total_seconds() < settings.AUTOMATION_POLL_TIMEOUT_SECONDS:
            raise AutomationError(
                409,
                "idempotency_in_progress",
                "An execution for this Idempotency-Key is still running.",
            )
        return None
    if existing_exec.status in {"no_anomaly", "completed", "partial", "failed", "blocked", "unanswerable"} or existing_exec.investigation_id is not None:
        ver_status = None
        if existing_exec.investigation_id is not None:
            latest_ver = db.execute(
                select(VerificationRun)
                .where(VerificationRun.investigation_id == existing_exec.investigation_id)
                .order_by(VerificationRun.verified_at.desc())
                .limit(1)
            ).scalar_one_or_none()
            ver_status = latest_ver.verification_status if latest_ver else None
        mon = db.get(MetricMonitor, existing_exec.monitor_id) if existing_exec.monitor_id else None
        return RunMonitorResponse(
            execution_id=existing_exec.id,
            monitor_id=existing_exec.monitor_id or uuid.UUID(int=0),
            correlation_id=existing_exec.correlation_id,
            status=existing_exec.status,
            anomaly_detected=bool(existing_exec.anomaly_detected),
            observed_value=existing_exec.observed_value,
            baseline_value=existing_exec.baseline_value,
            threshold_value=existing_exec.threshold_value or 0.0,
            sample_count=int((existing_exec.evaluation_summary_json or {}).get("sample_count", 0)),
            comparison_method=str((existing_exec.evaluation_summary_json or {}).get("comparison_method", "upper_threshold")),
            investigation_id=existing_exec.investigation_id,
            investigation_status=existing_exec.status if existing_exec.investigation_id else None,
            verification_status=ver_status,
            idempotent_replay=True,
            notification_webhook_url=mon.notification_webhook_url if mon else None,
            evaluation_summary=existing_exec.evaluation_summary_json or {},
        )
    return None


def _recover_existing_document_execution(
    db: Session,
    *,
    owner_id: uuid.UUID,
    idempotency_key: str | None,
) -> AutomationDocumentIngestResponse | None:
    """Before re-ingesting after a stale claim, reuse any already-persisted document execution."""
    if not idempotency_key or not idempotency_key.strip():
        return None
    existing_exec = db.execute(
        select(AutomationExecution)
        .where(
            AutomationExecution.owner_id == owner_id,
            AutomationExecution.idempotency_key == idempotency_key.strip()[:160],
            AutomationExecution.document_id.is_not(None),
        )
        .order_by(AutomationExecution.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if existing_exec is None or existing_exec.document_id is None:
        return None
    from app.models.document import Document

    doc = db.get(Document, existing_exec.document_id)
    if doc is None:
        return None
    if doc.status != "ready":
        raise AutomationError(
            422,
            existing_exec.error_category or "document_ingestion_failed",
            existing_exec.error_message or doc.error_message or "Document ingestion failed.",
        )
    return AutomationDocumentIngestResponse(
        execution_id=existing_exec.id,
        correlation_id=existing_exec.correlation_id,
        status="completed",
        document_id=doc.id,
        filename=doc.original_filename,
        chunk_count=doc.chunk_count,
        idempotent_replay=True,
    )


def complete_idempotency(
    db: Session,
    *,
    owner_id: uuid.UUID,
    operation: str,
    idempotency_key: str | None,
    request_hash: str | None,
    response_status: int,
    response_body: dict[str, Any],
) -> None:
    if not idempotency_key or not request_hash:
        return
    clean_key = idempotency_key.strip()[:160]
    existing = db.execute(
        select(AutomationIdempotencyKey)
        .where(
            AutomationIdempotencyKey.owner_id == owner_id,
            AutomationIdempotencyKey.operation == operation,
            AutomationIdempotencyKey.idempotency_key == clean_key,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if existing is not None:
        existing.status = "completed"
        existing.response_status = response_status
        existing.response_body_json = response_body
        existing.updated_at = datetime.now(timezone.utc)
        db.commit()


def release_idempotency(
    db: Session,
    *,
    owner_id: uuid.UUID,
    operation: str,
    idempotency_key: str | None,
) -> None:
    if not idempotency_key or not idempotency_key.strip():
        return
    clean_key = idempotency_key.strip()[:160]
    existing = db.execute(
        select(AutomationIdempotencyKey)
        .where(
            AutomationIdempotencyKey.owner_id == owner_id,
            AutomationIdempotencyKey.operation == operation,
            AutomationIdempotencyKey.idempotency_key == clean_key,
            AutomationIdempotencyKey.status == "in_progress",
        )
        .with_for_update()
    ).scalar_one_or_none()
    if existing is not None:
        db.delete(existing)
        db.commit()


# ---------------------------------------------------------------------------
# Controlled Metric Evaluation & Investigation Execution
# ---------------------------------------------------------------------------


def _evaluate_anomaly(
    *,
    observed: float,
    baseline: float | None,
    comparison_method: str,
    threshold: float,
    direction: str,
) -> tuple[bool, str]:
    if comparison_method == "upper_threshold":
        triggered = observed > threshold
        return triggered, f"observed ({observed}) > threshold ({threshold})"
    if comparison_method == "lower_threshold":
        triggered = observed < threshold
        return triggered, f"observed ({observed}) < threshold ({threshold})"
    if comparison_method == "pct_change":
        if baseline is None or baseline == 0:
            raise AutomationError(
                400,
                "invalid_baseline",
                "pct_change comparison requires a non-zero baseline value.",
            )
        pct_change = ((observed - baseline) / abs(baseline)) * 100.0
        if direction == "above":
            triggered = pct_change > threshold
        elif direction == "below":
            triggered = pct_change < -threshold
        else:
            triggered = abs(pct_change) > threshold
        return triggered, f"pct_change ({pct_change:.2f}%) vs threshold ({threshold}%, direction={direction})"
    raise AutomationError(400, "invalid_metric", f"Unsupported comparison_method '{comparison_method}'.")


def run_metric_monitor(
    db: Session,
    *,
    monitor_id: uuid.UUID,
    owner_id: uuid.UUID,
    credential_id: uuid.UUID | None,
    payload: RunMonitorRequest,
    idempotency_key: str | None = None,
    llm_provider: Any = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> RunMonitorResponse:
    monitor = db.get(MetricMonitor, monitor_id)
    if monitor is None or monitor.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Metric monitor not found.")
    if not monitor.is_enabled:
        raise AutomationError(403, "monitor_disabled", "Metric monitor is disabled.")

    req_summary = {
        "monitor_id": str(monitor_id),
        "trigger_type": payload.trigger_type,
        "workflow_name": payload.workflow_name,
    }
    req_hash, replayed = claim_idempotency(
        db,
        owner_id=owner_id,
        operation="run_monitor",
        idempotency_key=idempotency_key,
        request_payload=req_summary,
    )
    if replayed is not None:
        return RunMonitorResponse.model_validate(replayed)

    # Crash-safe recovery: if a prior attempt already persisted an execution/investigation
    # before dying prior to complete_idempotency(), reuse it instead of duplicating side effects.
    recovered_exec = _recover_existing_monitor_execution(
        db, owner_id=owner_id, idempotency_key=idempotency_key
    )
    if recovered_exec is not None:
        complete_idempotency(
            db,
            owner_id=owner_id,
            operation="run_monitor",
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            response_status=200,
            response_body=recovered_exec.model_dump(mode="json", exclude={"idempotent_replay"}),
        )
        return recovered_exec

    started_at = datetime.now(timezone.utc)
    correlation_id = payload.correlation_id or f"corr_{uuid.uuid4().hex[:16]}"
    execution = AutomationExecution(
        owner_id=owner_id,
        credential_id=credential_id,
        monitor_id=monitor.id,
        workflow_name=payload.workflow_name,
        n8n_execution_id=payload.n8n_execution_id,
        trigger_type=payload.trigger_type,
        idempotency_key=idempotency_key,
        correlation_id=correlation_id,
        status="investigation_running",
        threshold_value=monitor.threshold_value,
        notification_status="pending" if monitor.notification_webhook_url else "not_configured",
        started_at=started_at,
    )
    db.add(execution)
    db.commit()
    db.refresh(execution)

    try:
        agg_fn = _AGG_SQL[monitor.aggregation]
        schema_q = _quote_ident(monitor.schema_name, "schema_name")
        table_q = _quote_ident(monitor.table_name, "table_name")
        val_q = _quote_ident(monitor.value_column, "value_column")

        if monitor.time_column:
            time_q = _quote_ident(monitor.time_column, "time_column")
            sql_text = (
                f"SELECT "
                f"{agg_fn}(CASE WHEN {time_q} >= NOW() - (:w_days * INTERVAL '1 day') THEN {val_q} END) AS observed_val, "
                f"COUNT(CASE WHEN {time_q} >= NOW() - (:w_days * INTERVAL '1 day') THEN {val_q} END) AS sample_cnt, "
                f"{agg_fn}(CASE WHEN {time_q} < NOW() - (:w_days * INTERVAL '1 day') "
                f"AND {time_q} >= NOW() - (:b_days * INTERVAL '1 day') THEN {val_q} END) AS baseline_val "
                f"FROM {schema_q}.{table_q}"
            )
            params = [monitor.window_days, monitor.window_days, monitor.window_days, monitor.window_days + monitor.baseline_days]
        else:
            sql_text = (
                f"SELECT {agg_fn}({val_q}) AS observed_val, COUNT({val_q}) AS sample_cnt, "
                f"NULL::double precision AS baseline_val "
                f"FROM {schema_q}.{table_q}"
            )
            params = []

        # Use positional $1..$n placeholders for Phase 5 SQL execution
        if params:
            sql_text = (
                f"SELECT "
                f"{agg_fn}(CASE WHEN {time_q} >= NOW() - ($1 * INTERVAL '1 day') THEN {val_q} END) AS observed_val, "
                f"COUNT(CASE WHEN {time_q} >= NOW() - ($1 * INTERVAL '1 day') THEN {val_q} END) AS sample_cnt, "
                f"{agg_fn}(CASE WHEN {time_q} < NOW() - ($1 * INTERVAL '1 day') "
                f"AND {time_q} >= NOW() - ($2 * INTERVAL '1 day') THEN {val_q} END) AS baseline_val "
                f"FROM {schema_q}.{table_q}"
            )
            params = [monitor.window_days, monitor.window_days + monitor.baseline_days]

        qe = execute_query(
            db,
            sql_text=sql_text,
            connection_id=monitor.connection_id,
            parameters=params or None,
            query_source="automation",
            original_question=f"Scheduled metric check: {monitor.metric_name}",
            owner_id=owner_id,
        )
        if qe.status != "completed" or not qe.rows:
            raise AutomationError(
                502,
                qe.error_category or "query_failed",
                qe.error_message or "Metric evaluation query failed.",
            )

        row = qe.rows[0]
        if isinstance(row, dict):
            raw_obs = row.get("observed_val")
            sample_count = int(row.get("sample_cnt") or 0)
            raw_base = row.get("baseline_val")
        else:
            raw_obs = row[0] if len(row) > 0 else None
            sample_count = int(row[1] or 0) if len(row) > 1 else 0
            raw_base = row[2] if len(row) > 2 else None

        if sample_count < monitor.min_samples or raw_obs is None:
            execution.status = "failed"
            execution.anomaly_detected = False
            execution.error_category = "insufficient_samples"
            execution.error_message = (
                f"Metric '{monitor.metric_name}' has {sample_count} samples; minimum required is {monitor.min_samples}."
            )
            execution.completed_at = datetime.now(timezone.utc)
            execution.duration_ms = int((execution.completed_at - started_at).total_seconds() * 1000)
            db.commit()
            raise AutomationError(422, "insufficient_samples", execution.error_message)

        observed = float(raw_obs)
        baseline = float(raw_base) if raw_base is not None else None
        anomaly_detected, rule_summary = _evaluate_anomaly(
            observed=observed,
            baseline=baseline,
            comparison_method=monitor.comparison_method,
            threshold=monitor.threshold_value,
            direction=monitor.direction,
        )

        execution.observed_value = observed
        execution.baseline_value = baseline
        execution.anomaly_detected = anomaly_detected
        execution.evaluation_summary_json = {
            "metric_name": monitor.metric_name,
            "aggregation": monitor.aggregation,
            "sample_count": sample_count,
            "window_days": monitor.window_days,
            "baseline_days": monitor.baseline_days,
            "comparison_method": monitor.comparison_method,
            "rule_summary": rule_summary,
            "query_execution_id": str(qe.id),
        }
        monitor.last_run_at = datetime.now(timezone.utc)

        if not anomaly_detected:
            execution.status = "no_anomaly"
            execution.notification_status = "not_configured"
            execution.completed_at = datetime.now(timezone.utc)
            execution.duration_ms = int((execution.completed_at - started_at).total_seconds() * 1000)
            db.commit()
            resp = RunMonitorResponse(
                execution_id=execution.id,
                monitor_id=monitor.id,
                correlation_id=correlation_id,
                status="no_anomaly",
                anomaly_detected=False,
                observed_value=observed,
                baseline_value=baseline,
                threshold_value=monitor.threshold_value,
                sample_count=sample_count,
                comparison_method=monitor.comparison_method,
                notification_webhook_url=monitor.notification_webhook_url,
                evaluation_summary=execution.evaluation_summary_json,
            )
            complete_idempotency(
                db,
                owner_id=owner_id,
                operation="run_monitor",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                response_status=200,
                response_body=resp.model_dump(mode="json"),
            )
            return resp

        # Qualifying anomaly: launch existing Phase 12 + Phase 14 investigation
        question = (
            monitor.question_template.replace("{metric_name}", monitor.metric_name)
            .replace("{observed_value}", f"{observed:.4g}")
            .replace("{baseline_value}", f"{baseline:.4g}" if baseline is not None else "N/A")
            .replace("{threshold_value}", f"{monitor.threshold_value:.4g}")
        )
        heartbeat_idempotency(
            db,
            owner_id=owner_id,
            operation="run_monitor",
            idempotency_key=idempotency_key,
        )
        inv_res = orchestrate_investigation(
            db,
            request=OrchestrateInvestigationRequest(
                question=question,
                title=f"[Auto] {monitor.name} ({correlation_id})",
                connection_id=monitor.connection_id,
                document_ids=[],
            ),
            llm_provider=llm_provider,
            embedding_provider=embedding_provider,
            owner_id=owner_id,
        )
        execution.investigation_id = inv_res.investigation_id
        execution.status = inv_res.status
        execution.completed_at = datetime.now(timezone.utc)
        execution.duration_ms = int((execution.completed_at - started_at).total_seconds() * 1000)
        db.commit()

        latest_ver = db.execute(
            select(VerificationRun)
            .where(VerificationRun.investigation_id == inv_res.investigation_id)
            .order_by(VerificationRun.verified_at.desc())
            .limit(1)
        ).scalar_one_or_none()

        resp = RunMonitorResponse(
            execution_id=execution.id,
            monitor_id=monitor.id,
            correlation_id=correlation_id,
            status=inv_res.status,
            anomaly_detected=True,
            observed_value=observed,
            baseline_value=baseline,
            threshold_value=monitor.threshold_value,
            sample_count=sample_count,
            comparison_method=monitor.comparison_method,
            investigation_id=inv_res.investigation_id,
            investigation_status=inv_res.status,
            verification_status=latest_ver.verification_status if latest_ver else None,
            notification_webhook_url=monitor.notification_webhook_url,
            evaluation_summary=execution.evaluation_summary_json,
        )
        complete_idempotency(
            db,
            owner_id=owner_id,
            operation="run_monitor",
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            response_status=200,
            response_body=resp.model_dump(mode="json"),
        )
        return resp
    except (QueryConfigurationError, QueryExecutionError) as exc:
        release_idempotency(db, owner_id=owner_id, operation="run_monitor", idempotency_key=idempotency_key)
        execution.status = "failed"
        execution.error_category = exc.category
        execution.error_message = exc.message
        execution.completed_at = datetime.now(timezone.utc)
        execution.duration_ms = int((execution.completed_at - started_at).total_seconds() * 1000)
        db.commit()
        raise AutomationError(422, exc.category, exc.message) from exc
    except AutomationError as exc:
        release_idempotency(db, owner_id=owner_id, operation="run_monitor", idempotency_key=idempotency_key)
        if execution.status == "investigation_running":
            execution.status = "failed"
            execution.error_category = exc.category
            execution.error_message = exc.message
            execution.completed_at = datetime.now(timezone.utc)
            execution.duration_ms = int((execution.completed_at - started_at).total_seconds() * 1000)
            db.commit()
        raise
    except Exception as exc:
        release_idempotency(db, owner_id=owner_id, operation="run_monitor", idempotency_key=idempotency_key)
        logger.exception("Automation execution failed correlation_id=%s", correlation_id)
        execution.status = "failed"
        execution.error_category = "internal_error"
        execution.error_message = "Automation execution failed."
        execution.completed_at = datetime.now(timezone.utc)
        execution.duration_ms = int((execution.completed_at - started_at).total_seconds() * 1000)
        db.commit()
        raise AutomationError(500, "internal_error", "Automation execution failed.") from exc


def get_automation_investigation_report(
    db: Session,
    *,
    investigation_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> AutomationReportResponse:
    inv = db.get(Investigation, investigation_id)
    if inv is None or inv.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Investigation not found.")

    latest_ver = db.execute(
        select(VerificationRun)
        .where(VerificationRun.investigation_id == inv.id)
        .order_by(VerificationRun.verified_at.desc())
        .limit(1)
    ).scalar_one_or_none()

    findings = db.execute(
        select(Finding)
        .where(Finding.investigation_id == inv.id)
        .order_by(Finding.created_at.asc())
    ).scalars().all()

    evidence_count = len(
        db.execute(
            select(EvidenceRecord.id).where(EvidenceRecord.investigation_id == inv.id)
        ).scalars().all()
    )

    report_data = inv.report_payload_json or {}
    summary = report_data.get("summary") or report_data.get("answer") or report_data.get("explanation")
    limitations = list(report_data.get("limitations") or [])

    return AutomationReportResponse(
        investigation_id=inv.id,
        status=inv.status,
        is_terminal=inv.status in _TERMINAL_INVESTIGATION_STATUSES,
        question=inv.original_question or inv.title,
        summary=summary,
        verification_status=latest_ver.verification_status if latest_ver else None,
        findings=[
            {
                "id": str(f.id),
                "claim": f.finding_text,
                "verification_status": f.verification_status,
                "confidence": f.confidence,
            }
            for f in findings
        ],
        evidence_count=evidence_count,
        limitations=limitations,
        report_path=f"/investigations/{inv.id}",
    )


def _hash_upload_file_content(upload_file: Any) -> str:
    fobj = getattr(upload_file, "file", None)
    if fobj is None:
        return ""
    pos = fobj.tell()
    fobj.seek(0)
    h = hashlib.sha256()
    while True:
        chunk = fobj.read(65536)
        if not chunk:
            break
        h.update(chunk)
    fobj.seek(pos)
    return h.hexdigest()


def ingest_automation_document(
    db: Session,
    *,
    upload_file: Any,
    title: str | None,
    owner_id: uuid.UUID,
    credential_id: uuid.UUID | None,
    idempotency_key: str | None = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> AutomationDocumentIngestResponse:
    content_sha256 = _hash_upload_file_content(upload_file)
    req_payload = {
        "filename": getattr(upload_file, "filename", "unknown"),
        "title": title,
        "content_sha256": content_sha256,
    }
    req_hash, replayed = claim_idempotency(
        db,
        owner_id=owner_id,
        operation="ingest_document",
        idempotency_key=idempotency_key,
        request_payload=req_payload,
    )
    if replayed is not None:
        return AutomationDocumentIngestResponse.model_validate(replayed)

    # Crash-safe recovery: reuse existing document execution if prior attempt crashed post-commit
    recovered_doc = _recover_existing_document_execution(
        db, owner_id=owner_id, idempotency_key=idempotency_key
    )
    if recovered_doc is not None:
        complete_idempotency(
            db,
            owner_id=owner_id,
            operation="ingest_document",
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            response_status=201,
            response_body=recovered_doc.model_dump(mode="json", exclude={"idempotent_replay"}),
        )
        return recovered_doc

    started_at = datetime.now(timezone.utc)
    correlation_id = f"doc_{uuid.uuid4().hex[:16]}"
    try:
        doc = upload_and_ingest_document(
            db,
            upload_file=upload_file,
            title=title,
            embedding_provider=embedding_provider,
            owner_id=owner_id,
        )
        if doc.status != "ready":
            if getattr(doc, "extraction_status", None) == "failed":
                err_cat = "document_extraction_failed"
            elif getattr(doc, "embedding_status", None) == "failed":
                err_cat = "document_embedding_failed"
            else:
                err_cat = "document_ingestion_failed"
            err_msg = getattr(doc, "error_message", None) or f"Document processing ended with status '{doc.status}'."
            execution = AutomationExecution(
                owner_id=owner_id,
                credential_id=credential_id,
                workflow_name="document_ingestion",
                trigger_type="webhook",
                idempotency_key=idempotency_key,
                correlation_id=correlation_id,
                status="failed",
                document_id=doc.id,
                notification_status="not_configured",
                error_category=err_cat,
                error_message=err_msg[:500],
                started_at=started_at,
                completed_at=datetime.now(timezone.utc),
                duration_ms=int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000),
            )
            db.add(execution)
            db.commit()
            db.refresh(execution)
            release_idempotency(
                db, owner_id=owner_id, operation="ingest_document", idempotency_key=idempotency_key
            )
            raise AutomationError(422, err_cat, err_msg)

        execution = AutomationExecution(
            owner_id=owner_id,
            credential_id=credential_id,
            workflow_name="document_ingestion",
            trigger_type="webhook",
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
            status="completed",
            document_id=doc.id,
            notification_status="not_configured",
            started_at=started_at,
            completed_at=datetime.now(timezone.utc),
            duration_ms=int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000),
        )
        db.add(execution)
        db.commit()
        db.refresh(execution)

        resp = AutomationDocumentIngestResponse(
            execution_id=execution.id,
            correlation_id=correlation_id,
            status="completed",
            document_id=doc.id,
            filename=doc.original_filename,
            chunk_count=doc.chunk_count,
        )
        complete_idempotency(
            db,
            owner_id=owner_id,
            operation="ingest_document",
            idempotency_key=idempotency_key,
            request_hash=req_hash,
            response_status=201,
            response_body=resp.model_dump(mode="json"),
        )
        return resp
    except AutomationError:
        raise
    except Exception:
        release_idempotency(db, owner_id=owner_id, operation="ingest_document", idempotency_key=idempotency_key)
        raise


def record_polling_timeout(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: PollingTimeoutRequest,
) -> AutomationExecution:
    execution = db.get(AutomationExecution, execution_id)
    if execution is None or execution.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Automation execution not found.")
    execution.status = "timed_out"
    execution.error_category = "polling_timeout"
    execution.error_message = payload.error_message
    execution.retry_count = max(execution.retry_count, payload.poll_attempts)
    execution.completed_at = datetime.now(timezone.utc)
    if payload.elapsed_seconds > 0:
        execution.duration_ms = payload.elapsed_seconds * 1000
    db.commit()
    db.refresh(execution)
    return execution


def record_notification_outcome(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: NotificationOutcomeRequest,
) -> AutomationExecution:
    execution = db.get(AutomationExecution, execution_id)
    if execution is None or execution.owner_id != owner_id:
        raise AutomationError(404, "not_found", "Automation execution not found.")
    execution.notification_status = payload.notification_status
    execution.retry_count = max(execution.retry_count, payload.retry_count)
    if payload.notification_status == "failed" and execution.status in _TERMINAL_INVESTIGATION_STATUSES:
        # Preserve successful investigation status; store notification error safely
        if not execution.error_category:
            execution.error_category = payload.error_category or "notification_delivery_failed"
        if not execution.error_message:
            execution.error_message = payload.error_message
    db.commit()
    db.refresh(execution)
    return execution


def list_automation_executions(
    db: Session,
    *,
    owner_id: uuid.UUID,
    status: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[AutomationExecution], int]:
    filters = [AutomationExecution.owner_id == owner_id]
    if status:
        filters.append(AutomationExecution.status == status)
    total = len(
        db.execute(select(AutomationExecution.id).where(*filters)).scalars().all()
    )
    items = list(
        db.execute(
            select(AutomationExecution)
            .where(*filters)
            .order_by(AutomationExecution.started_at.desc())
            .limit(limit)
            .offset(offset)
        ).scalars().all()
    )
    return items, total
