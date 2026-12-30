import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    get_client_ip,
    get_current_session_and_user,
    get_current_user,
    require_admin,
)
from app.config import settings
from app.database import get_db
from app.models.auth import SecurityAuditLog, User, UserSession
from app.schemas.auth import (
    AdminClaimLegacyResponse,
    AdminCreateResetTokenResponse,
    AdminUserUpdateRequest,
    AuthSessionResponse,
    LoginRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SecurityAuditLogResponse,
    UserProfileResponse,
)
from app.services import auth as auth_service
from app.services.auth import AuthError
from app.services.security import RateLimitExceededError, auth_rate_limiter, record_audit_event

router = APIRouter(
    prefix="/api/auth",
    tags=["Authentication & Security"],
)


def _apply_session_cookies(response: Response, *, raw_token: str, csrf_token: str) -> None:
    max_age = settings.AUTH_SESSION_TTL_HOURS * 3600
    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=raw_token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=settings.AUTH_COOKIE_SECURE,
        path="/",
    )
    response.set_cookie(
        key=settings.AUTH_CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        samesite="lax",
        secure=settings.AUTH_COOKIE_SECURE,
        path="/",
    )


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(key=settings.AUTH_COOKIE_NAME, path="/")
    response.delete_cookie(key=settings.AUTH_CSRF_COOKIE_NAME, path="/")


@router.post("/register", response_model=UserProfileResponse, status_code=201)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    if not settings.AUTH_ALLOW_PUBLIC_REGISTRATION:
        raise HTTPException(status_code=403, detail="Public registration is disabled.")
    ip = get_client_ip(request)
    try:
        auth_rate_limiter.check(
            f"register:{ip or 'unknown'}",
            max_attempts=settings.AUTH_RATE_LIMIT_MAX_ATTEMPTS,
            window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=exc.message)

    try:
        return auth_service.register_user(
            db,
            email=payload.email,
            password=payload.password,
            display_name=payload.display_name,
            role="analyst",
            ip_address=ip,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@router.post("/login", response_model=AuthSessionResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    try:
        auth_rate_limiter.check(
            f"login:{ip or 'unknown'}",
            max_attempts=settings.AUTH_RATE_LIMIT_MAX_ATTEMPTS,
            window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=exc.message)

    try:
        user, sess, raw_token = auth_service.authenticate_user(
            db,
            email=payload.email,
            password=payload.password,
            user_agent=request.headers.get("user-agent"),
            ip_address=ip,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)

    _apply_session_cookies(response, raw_token=raw_token, csrf_token=sess.csrf_token)
    return AuthSessionResponse(
        user=UserProfileResponse.model_validate(user),
        csrf_token=sess.csrf_token,
        expires_at=sess.expires_at,
    )


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    resolved: tuple[User, UserSession] = Depends(get_current_session_and_user),
    db: Session = Depends(get_db),
):
    _, sess = resolved
    auth_service.revoke_session(db, session=sess, ip_address=get_client_ip(request))
    _clear_session_cookies(response)
    return Response(status_code=204)


@router.get("/me", response_model=UserProfileResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return UserProfileResponse.model_validate(current_user)


@router.post("/reset-password", status_code=200)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    try:
        auth_rate_limiter.check(
            f"reset:{ip or 'unknown'}",
            max_attempts=settings.AUTH_RATE_LIMIT_MAX_ATTEMPTS,
            window_seconds=settings.AUTH_RATE_LIMIT_WINDOW_SECONDS,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(status_code=429, detail=exc.message)

    try:
        auth_service.reset_password_with_token(
            db,
            raw_token=payload.token,
            new_password=payload.new_password,
            ip_address=ip,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    return {"message": "Password reset successful. Please sign in again."}


@router.get("/admin/users", response_model=list[UserProfileResponse])
def admin_list_users(
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    users = list(db.execute(select(User).order_by(User.created_at.asc())).scalars().all())
    return [UserProfileResponse.model_validate(u) for u in users]


@router.patch("/admin/users/{user_id}", response_model=UserProfileResponse)
def admin_update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdateRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    ip = get_client_ip(request)
    if payload.role is not None and payload.role != target.role:
        target.role = payload.role
        record_audit_event(
            db,
            event_type="role_changed",
            actor_user_id=admin.id,
            target_user_id=target.id,
            resource_type="user",
            resource_id=str(target.id),
            success=True,
            detail=f"role={payload.role}",
            ip_address=ip,
            commit=False,
        )
    if payload.is_active is not None and payload.is_active != target.is_active:
        target.is_active = payload.is_active
        if not payload.is_active:
            auth_service.revoke_all_user_sessions(db, target.id)
        record_audit_event(
            db,
            event_type="user_status_changed",
            actor_user_id=admin.id,
            target_user_id=target.id,
            resource_type="user",
            resource_id=str(target.id),
            success=True,
            detail=f"is_active={payload.is_active}",
            ip_address=ip,
            commit=False,
        )
    db.commit()
    db.refresh(target)
    return UserProfileResponse.model_validate(target)


@router.post("/admin/users/{user_id}/reset-token", response_model=AdminCreateResetTokenResponse)
def admin_create_reset_token(
    user_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        raw_token, expires_at = auth_service.create_password_reset_token(
            db,
            target_user_id=user_id,
            actor_admin=admin,
            ip_address=get_client_ip(request),
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)

    return AdminCreateResetTokenResponse(
        user_id=user_id,
        reset_token=raw_token,
        expires_at=expires_at,
        note="Deliver this single-use token out-of-band; email delivery is not configured.",
    )


@router.post("/admin/claim-legacy", response_model=AdminClaimLegacyResponse)
def admin_claim_legacy(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    counts = auth_service.claim_legacy_resources(
        db,
        admin_user=admin,
        ip_address=get_client_ip(request),
    )
    return AdminClaimLegacyResponse(
        claimed_counts=counts,
        total_claimed=sum(counts.values()),
    )


@router.get("/admin/audit-logs", response_model=list[SecurityAuditLogResponse])
def admin_list_audit_logs(
    limit: int = 100,
    _admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    bounded = max(1, min(limit, 500))
    logs = list(
        db.execute(
            select(SecurityAuditLog)
            .order_by(SecurityAuditLog.created_at.desc())
            .limit(bounded)
        )
        .scalars()
        .all()
    )
    return [SecurityAuditLogResponse.model_validate(x) for x in logs]
