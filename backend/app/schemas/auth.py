from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

UserRole = Literal["admin", "analyst", "viewer"]


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=10, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=120)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., min_length=3, max_length=320)
    password: str = Field(..., min_length=1, max_length=128)


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    display_name: str
    role: UserRole | str
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None = None


class AuthSessionResponse(BaseModel):
    user: UserProfileResponse
    csrf_token: str
    expires_at: datetime


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(..., min_length=16, max_length=256)
    new_password: str = Field(..., min_length=10, max_length=128)


class AdminCreateResetTokenResponse(BaseModel):
    user_id: UUID
    reset_token: str
    expires_at: datetime
    note: str


class AdminUserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: UserRole | None = None
    is_active: bool | None = None


class AdminClaimLegacyResponse(BaseModel):
    claimed_counts: dict[str, int]
    total_claimed: int


class SecurityAuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_type: str
    actor_user_id: UUID | None
    target_user_id: UUID | None
    resource_type: str | None
    resource_id: str | None
    success: bool
    detail: str | None
    ip_address: str | None
    created_at: datetime
