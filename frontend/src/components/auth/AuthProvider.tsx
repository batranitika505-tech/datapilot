"use client";

import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { getCurrentUser, loginUser, logoutUser, registerUser } from "@/lib/api/auth";
import { setUnauthorizedHandler } from "@/lib/api/client";
import type { LoginRequest, RegisterRequest, UserProfileResponse } from "@/lib/api/types";

export const PUBLIC_AUTH_ROUTES = new Set(["/login", "/register", "/reset-password"]);

export interface AuthContextValue {
  user: UserProfileResponse | null;
  loading: boolean;
  login: (payload: LoginRequest) => Promise<UserProfileResponse>;
  register: (payload: RegisterRequest) => Promise<UserProfileResponse>;
  logout: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({
  children,
  initialUser = null,
  skipInitialFetch = false,
}: {
  children: ReactNode;
  initialUser?: UserProfileResponse | null;
  skipInitialFetch?: boolean;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const [user, setUser] = useState<UserProfileResponse | null>(initialUser);
  const [loading, setLoading] = useState<boolean>(!skipInitialFetch && initialUser === null);

  const isPublicRoute = PUBLIC_AUTH_ROUTES.has(pathname);

  const refreshUser = useCallback(async () => {
    try {
      const me = await getCurrentUser();
      setUser(me);
    } catch {
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (skipInitialFetch || initialUser !== null) {
      setLoading(false);
      return;
    }
    void refreshUser();
  }, [initialUser, refreshUser, skipInitialFetch]);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null);
      if (!PUBLIC_AUTH_ROUTES.has(pathname)) {
        router.replace("/login");
      }
    });
    return () => setUnauthorizedHandler(null);
  }, [pathname, router]);

  useEffect(() => {
    if (loading) return;
    if (!user && !isPublicRoute) {
      router.replace("/login");
    } else if (user && isPublicRoute) {
      router.replace("/");
    }
  }, [isPublicRoute, loading, router, user]);

  const login = useCallback(async (payload: LoginRequest) => {
    const session = await loginUser(payload);
    setUser(session.user);
    return session.user;
  }, []);

  const register = useCallback(async (payload: RegisterRequest) => {
    const created = await registerUser(payload);
    return created;
  }, []);

  const logout = useCallback(async () => {
    await logoutUser();
    setUser(null);
    router.replace("/login");
  }, [router]);

  const value = useMemo<AuthContextValue>(
    () => ({ user, loading, login, register, logout, refreshUser }),
    [loading, login, logout, refreshUser, register, user]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
