"use client";

/** Web Admin API client (MVP-007). Token is memory-only (XSS minimization,
 * same decision as the Mini App); on 401 the app redirects to /login. */

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8001";

let token: string | null = null;
let permissions: string[] = [];

export function setAuth(newToken: string, newPermissions: string[] = []): void {
  token = newToken;
  permissions = newPermissions;
}

export function clearAuth(): void {
  token = null;
  permissions = [];
}

export function getToken(): string | null {
  return token;
}

/** RBAC check against the user's PERMISSION codes (owner/TM/analyst …), NOT
 * role codes — review MVP-012: the old implementation compared role codes
 * against permission codes, so every UI gate was always false. */
export function hasPermission(code: string): boolean {
  return permissions.includes(code);
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (resp.status === 401 && typeof window !== "undefined" && token) {
    clearAuth();
    // Non-React module (API client): router is unavailable here.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.href = "/login";
    throw new ApiError(401, "Session expired");
  }
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const body = (await resp.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(resp.status, detail);
  }
  if (resp.status === 204) return undefined as T;
  return (await resp.json()) as T;
}

export interface Me {
  user: { id: number; email: string | null; display_name: string | null };
  roles: string[];
  permissions: string[];
}

export async function login(email: string, password: string): Promise<Me> {
  const resp = await fetch(`${API_BASE}/api/v1/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!resp.ok) throw new ApiError(resp.status, "Invalid email or password");
  const data = (await resp.json()) as {
    access_token: string;
    user: { id: number; email: string | null; display_name: string | null };
  };
  setAuth(data.access_token);
  const me = await apiFetch<Me>("/api/v1/auth/me");
  return me;
}
