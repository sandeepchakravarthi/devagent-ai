import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, configureClient } from "../api/client";
import type { Session } from "../api/types";
import { TOKEN_STORAGE_KEY } from "../config";

interface AuthState {
  session: Session | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  can: (permission: string) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

function readStoredToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

function storeToken(token: string | null): void {
  try {
    if (token) sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    else sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // storage unavailable (private mode); the session lives in memory only
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [token, setToken] = useState<string | null>(readStoredToken);
  const [loading, setLoading] = useState<boolean>(() => readStoredToken() !== null);

  const logout = useCallback(() => {
    storeToken(null);
    setToken(null);
    setSession(null);
  }, []);

  configureClient(() => token, logout);

  useEffect(() => {
    if (!token || session) return;
    api
      .me()
      .then((me) => setSession(me))
      .catch(() => logout())
      .finally(() => setLoading(false));
  }, [token, session, logout]);

  const login = useCallback(async (email: string, password: string) => {
    const result = await api.login(email, password);
    storeToken(result.access_token);
    setToken(result.access_token);
    setSession(result);
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      session,
      loading,
      login,
      logout,
      can: (permission) => Boolean(session?.permissions.includes(permission)),
    }),
    [session, loading, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside <AuthProvider>");
  return context;
}
