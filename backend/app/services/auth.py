from datetime import datetime, timedelta, timezone
import secrets
import uuid

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import settings
from app.models.analysis_run import AnalysisRun
from app.models.auth import PasswordResetToken, User, UserSession
from app.models.combined_investigation import CombinedInvestigation
from app.models.connection import DatabaseConnection
from app.models.dataset import Dataset
from app.models.document import Document
from app.models.evidence_verification import EvidenceRecord, Finding, VerificationRun
from app.models.investigation import Investigation
from app.models.natural_language_query import NaturalLanguageQuery
from app.models.query_execution import QueryExecution
from app.services.security import (
    hash_password,
    hash_token,
    normalize_email,
    record_audit_event,
    validate_password_strength,
    verify_password,
)


class AuthError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def register_user(
    db: Session,
    *,
    email: str,
    password: str,
    display_name: str,
    role: str = "analyst",
    ip_address: str | None = None,
) -> User:
    try:
        norm_email = normalize_email(email)
        validate_password_strength(password)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    clean_name = display_name.strip()
    if not clean_name:
        raise AuthError(400, "Display name must not be empty.")

    existing = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if existing is not None:
        record_audit_event(
            db,
            event_type="register_duplicate",
            success=False,
            detail="Duplicate registration attempt",
            ip_address=ip_address,
        )
        raise AuthError(409, "An account with this email already exists.")

    user = User(
        email=norm_email,
        password_hash=hash_password(password),
        display_name=clean_name,
        role=role,
        is_active=True,
    )
    db.add(user)
    db.flush()
    record_audit_event(
        db,
        event_type="register",
        actor_user_id=user.id,
        target_user_id=user.id,
        resource_type="user",
        resource_id=str(user.id),
        success=True,
        ip_address=ip_address,
        commit=False,
    )
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(
    db: Session,
    *,
    email: str,
    password: str,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[User, UserSession, str]:
    try:
        norm_email = normalize_email(email)
    except ValueError:
        record_audit_event(
            db,
            event_type="login_failed",
            success=False,
            detail="Invalid email format",
            ip_address=ip_address,
        )
        raise AuthError(401, "Invalid email or password.")

    user = db.execute(select(User).where(User.email == norm_email)).scalar_one_or_none()
    if user is None or not verify_password(password, user.password_hash) or not user.is_active:
        record_audit_event(
            db,
            event_type="login_failed",
            actor_user_id=user.id if user is not None else None,
            success=False,
            detail="Invalid credentials or inactive account",
            ip_address=ip_address,
        )
        raise AuthError(401, "Invalid email or password.")

    now = datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(24)
    expires_at = now + timedelta(hours=settings.AUTH_SESSION_TTL_HOURS)

    sess = UserSession(
        user_id=user.id,
        token_hash=hash_token(raw_token),
        csrf_token=csrf_token,
        expires_at=expires_at,
        user_agent=user_agent[:512] if user_agent else None,
        ip_address=ip_address[:64] if ip_address else None,
    )
    user.last_login_at = now
    db.add(sess)
    record_audit_event(
        db,
        event_type="login_success",
        actor_user_id=user.id,
        resource_type="session",
        success=True,
        ip_address=ip_address,
        commit=False,
    )
    db.commit()
    db.refresh(user)
    db.refresh(sess)
    return user, sess, raw_token


def get_active_session_and_user(
    db: Session, raw_token: str
) -> tuple[User, UserSession] | None:
    if not raw_token:
        return None
    now = datetime.now(timezone.utc)
    th = hash_token(raw_token)
    sess = db.execute(
        select(UserSession).where(
            UserSession.token_hash == th,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > now,
        )
    ).scalar_one_or_none()
    if sess is None:
        return None
    user = db.get(User, sess.user_id)
    if user is None or not user.is_active:
        return None
    return user, sess


def revoke_session(
    db: Session, *, session: UserSession, ip_address: str | None = None
) -> None:
    session.revoked_at = datetime.now(timezone.utc)
    record_audit_event(
        db,
        event_type="logout",
        actor_user_id=session.user_id,
        resource_type="session",
        resource_id=str(session.id),
        success=True,
        ip_address=ip_address,
        commit=False,
    )
    db.commit()


def revoke_all_user_sessions(db: Session, user_id: uuid.UUID) -> None:
    now = datetime.now(timezone.utc)
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def create_password_reset_token(
    db: Session,
    *,
    target_user_id: uuid.UUID,
    actor_admin: User,
    ip_address: str | None = None,
) -> tuple[str, datetime]:
    target = db.get(User, target_user_id)
    if target is None:
        raise AuthError(404, "User not found.")

    raw_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.AUTH_RESET_TOKEN_TTL_MINUTES)
    prt = PasswordResetToken(
        user_id=target.id,
        token_hash=hash_token(raw_token),
        expires_at=expires_at,
        created_by_user_id=actor_admin.id,
    )
    db.add(prt)
    record_audit_event(
        db,
        event_type="password_reset_token_issued",
        actor_user_id=actor_admin.id,
        target_user_id=target.id,
        resource_type="user",
        resource_id=str(target.id),
        success=True,
        ip_address=ip_address,
        commit=False,
    )
    db.commit()
    return raw_token, expires_at


def reset_password_with_token(
    db: Session,
    *,
    raw_token: str,
    new_password: str,
    ip_address: str | None = None,
) -> None:
    try:
        validate_password_strength(new_password)
    except ValueError as exc:
        raise AuthError(400, str(exc)) from exc

    now = datetime.now(timezone.utc)
    prt = db.execute(
        select(PasswordResetToken)
        .where(
            PasswordResetToken.token_hash == hash_token(raw_token),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at > now,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if prt is None:
        record_audit_event(
            db,
            event_type="password_reset_failed",
            success=False,
            detail="Invalid or expired reset token",
            ip_address=ip_address,
        )
        raise AuthError(400, "Invalid or expired password reset token.")

    user = db.get(User, prt.user_id)
    if user is None or not user.is_active:
        raise AuthError(400, "Invalid or expired password reset token.")

    user.password_hash = hash_password(new_password)
    prt.used_at = now
    revoke_all_user_sessions(db, user.id)
    record_audit_event(
        db,
        event_type="password_reset",
        actor_user_id=user.id,
        target_user_id=user.id,
        resource_type="user",
        resource_id=str(user.id),
        success=True,
        ip_address=ip_address,
        commit=False,
    )
    db.commit()


def claim_legacy_resources(
    db: Session, *, admin_user: User, ip_address: str | None = None
) -> dict[str, int]:
    models_map = {
        "database_connections": DatabaseConnection,
        "datasets": Dataset,
        "documents": Document,
        "query_executions": QueryExecution,
        "natural_language_queries": NaturalLanguageQuery,
        "investigations": Investigation,
        "combined_investigations": CombinedInvestigation,
        "analysis_runs": AnalysisRun,
        "findings": Finding,
        "evidence_records": EvidenceRecord,
        "verification_runs": VerificationRun,
    }
    counts: dict[str, int] = {}
    for name, model in models_map.items():
        res = db.execute(
            update(model).where(model.owner_id.is_(None)).values(owner_id=admin_user.id)
        )
        counts[name] = int(res.rowcount or 0)

    record_audit_event(
        db,
        event_type="legacy_claimed",
        actor_user_id=admin_user.id,
        resource_type="legacy_resources",
        success=True,
        detail=f"total_claimed={sum(counts.values())}",
        ip_address=ip_address,
        commit=False,
    )
    db.commit()
    return counts


def admin_update_user(
    db: Session,
    *,
    target_user_id: uuid.UUID,
    actor_admin: User,
    role: str | None = None,
    is_active: bool | None = None,
    ip_address: str | None = None,
) -> User:
    """Update user role/status with transaction-safe last-admin and self-lockout protection."""
    locked_users = list(
        db.execute(
            select(User)
            .where((User.id == target_user_id) | ((User.role == "admin") & (User.is_active.is_(True))))
            .order_by(User.id.asc())
            .with_for_update()
        )
        .scalars()
        .all()
    )
    target = next((u for u in locked_users if u.id == target_user_id), None)
    if target is None:
        raise AuthError(404, "User not found.")

    if target.id == actor_admin.id and role is not None and role != "admin":
        record_audit_event(
            db,
            event_type="admin_lockout_prevented",
            actor_user_id=actor_admin.id,
            target_user_id=target.id,
            resource_type="user",
            resource_id=str(target.id),
            success=False,
            detail="self_demotion_blocked",
            ip_address=ip_address,
        )
        raise AuthError(400, "Administrators cannot demote their own role.")

    if target.id == actor_admin.id and is_active is False:
        record_audit_event(
            db,
            event_type="admin_lockout_prevented",
            actor_user_id=actor_admin.id,
            target_user_id=target.id,
            resource_type="user",
            resource_id=str(target.id),
            success=False,
            detail="self_deactivation_blocked",
            ip_address=ip_address,
        )
        raise AuthError(400, "Administrators cannot deactivate their own account.")

    resulting_role = role if role is not None else target.role
    resulting_active = is_active if is_active is not None else target.is_active
    if target.role == "admin" and target.is_active and (resulting_role != "admin" or not resulting_active):
        other_active_admins = [
            u for u in locked_users if u.id != target.id and u.role == "admin" and u.is_active
        ]
        if not other_active_admins:
            record_audit_event(
                db,
                event_type="admin_lockout_prevented",
                actor_user_id=actor_admin.id,
                target_user_id=target.id,
                resource_type="user",
                resource_id=str(target.id),
                success=False,
                detail="last_active_admin_blocked",
                ip_address=ip_address,
            )
            raise AuthError(409, "Cannot remove or deactivate the last active administrator.")

    if role is not None and role != target.role:
        target.role = role
        record_audit_event(
            db,
            event_type="role_changed",
            actor_user_id=actor_admin.id,
            target_user_id=target.id,
            resource_type="user",
            resource_id=str(target.id),
            success=True,
            detail=f"role={role}",
            ip_address=ip_address,
            commit=False,
        )
    if is_active is not None and is_active != target.is_active:
        target.is_active = is_active
        if not is_active:
            revoke_all_user_sessions(db, target.id)
        record_audit_event(
            db,
            event_type="user_status_changed",
            actor_user_id=actor_admin.id,
            target_user_id=target.id,
            resource_type="user",
            resource_id=str(target.id),
            success=True,
            detail=f"is_active={is_active}",
            ip_address=ip_address,
            commit=False,
        )
    db.commit()
    db.refresh(target)
    return target
