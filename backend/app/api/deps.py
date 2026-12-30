from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.auth import User, UserSession
from app.services.auth import get_active_session_and_user
from app.services.security import constant_time_equals, record_audit_event

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def get_client_ip(request: Request) -> str | None:
    if request.client and request.client.host:
        return request.client.host
    return None


def _extract_session_token(request: Request) -> tuple[str | None, bool]:
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token, False
    cookie_token = request.cookies.get(settings.AUTH_COOKIE_NAME)
    if cookie_token:
        return cookie_token, True
    return None, False


def get_current_session_and_user(
    request: Request,
    db: Session = Depends(get_db),
) -> tuple[User, UserSession]:
    raw_token, via_cookie = _extract_session_token(request)
    if not raw_token:
        raise HTTPException(status_code=401, detail="Authentication required.")

    resolved = get_active_session_and_user(db, raw_token)
    if resolved is None:
        raise HTTPException(status_code=401, detail="Invalid or expired session.")

    user, session = resolved

    if via_cookie and request.method.upper() in _MUTATING_METHODS:
        header_csrf = request.headers.get("x-csrf-token") or ""
        cookie_csrf = request.cookies.get(settings.AUTH_CSRF_COOKIE_NAME) or ""
        if (
            not header_csrf
            or not constant_time_equals(header_csrf, session.csrf_token)
            or (cookie_csrf and not constant_time_equals(cookie_csrf, session.csrf_token))
        ):
            record_audit_event(
                db,
                event_type="authorization_denied",
                actor_user_id=user.id,
                resource_type="csrf",
                success=False,
                detail="CSRF token mismatch",
                ip_address=get_client_ip(request),
            )
            raise HTTPException(status_code=403, detail="CSRF validation failed.")

    return user, session


def get_current_user(
    resolved: tuple[User, UserSession] = Depends(get_current_session_and_user),
) -> User:
    return resolved[0]


def require_analyst_or_admin(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    if current_user.role not in ("admin", "analyst"):
        record_audit_event(
            db,
            event_type="authorization_denied",
            actor_user_id=current_user.id,
            resource_type="role_check",
            success=False,
            detail=f"Role '{current_user.role}' cannot perform mutating operation",
            ip_address=get_client_ip(request),
        )
        raise HTTPException(
            status_code=403,
            detail="Insufficient permissions. Viewer accounts are read-only.",
        )
    return current_user


def require_admin(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> User:
    if current_user.role != "admin":
        record_audit_event(
            db,
            event_type="authorization_denied",
            actor_user_id=current_user.id,
            resource_type="admin_check",
            success=False,
            detail=f"Role '{current_user.role}' attempted admin operation",
            ip_address=get_client_ip(request),
        )
        raise HTTPException(status_code=403, detail="Administrator privileges required.")
    return current_user


def verify_resource_owner(resource, current_user: User, detail: str = "Resource not found."):
    """Enforce strict ownership check (returns 404 to prevent cross-user IDOR enumeration)."""
    if resource is None or getattr(resource, "owner_id", None) != current_user.id:
        raise HTTPException(status_code=404, detail=detail)
    return resource
