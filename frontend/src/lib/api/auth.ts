import { apiFetch, setCsrfToken } from "./client";
import type {
  AdminClaimLegacyResponse,
  AdminCreateResetTokenResponse,
  AdminUserUpdateRequest,
  AuthSessionResponse,
  LoginRequest,
  RegisterRequest,
  ResetPasswordRequest,
  SecurityAuditLogResponse,
  UserProfileResponse,
} from "./types";

export function registerUser(payload: RegisterRequest): Promise<UserProfileResponse> {
  return apiFetch<UserProfileResponse>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function loginUser(payload: LoginRequest): Promise<AuthSessionResponse> {
  const session = await apiFetch<AuthSessionResponse>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  setCsrfToken(session.csrf_token);
  return session;
}

export async function logoutUser(): Promise<void> {
  try {
    await apiFetch<void>("/api/auth/logout", {
      method: "POST",
    });
  } finally {
    setCsrfToken(null);
  }
}

export function getCurrentUser(): Promise<UserProfileResponse> {
  return apiFetch<UserProfileResponse>("/api/auth/me");
}

export function resetPassword(payload: ResetPasswordRequest): Promise<{ message: string }> {
  return apiFetch<{ message: string }>("/api/auth/reset-password", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function adminListUsers(): Promise<UserProfileResponse[]> {
  return apiFetch<UserProfileResponse[]>("/api/auth/admin/users");
}

export function adminUpdateUser(
  userId: string,
  payload: AdminUserUpdateRequest
): Promise<UserProfileResponse> {
  return apiFetch<UserProfileResponse>(`/api/auth/admin/users/${userId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function adminCreateResetToken(userId: string): Promise<AdminCreateResetTokenResponse> {
  return apiFetch<AdminCreateResetTokenResponse>(`/api/auth/admin/users/${userId}/reset-token`, {
    method: "POST",
  });
}

export function adminClaimLegacy(): Promise<AdminClaimLegacyResponse> {
  return apiFetch<AdminClaimLegacyResponse>("/api/auth/admin/claim-legacy", {
    method: "POST",
  });
}

export function adminListAuditLogs(limit = 100): Promise<SecurityAuditLogResponse[]> {
  return apiFetch<SecurityAuditLogResponse[]>(`/api/auth/admin/audit-logs?limit=${limit}`);
}
