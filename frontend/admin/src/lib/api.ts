"use client";

import { useSyncExternalStore } from "react";

/** Web Admin API client (MVP-007). The session token lives in
 * sessionStorage (survives a page reload — a memory-only token logged the
 * user out on every F5; it dies with the browser session, unlike
 * localStorage). The Mini App keeps its stricter memory-only rule. On 401
 * the app redirects to /login. */

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8001";

const TOKEN_KEY = "tgi_admin_token";
const PERMISSIONS_KEY = "tgi_admin_permissions";

let token: string | null = null;
let permissions: string[] = [];
// Components using usePermission re-render when the stored permissions change.
const listeners = new Set<() => void>();

function notifyListeners(): void {
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

if (typeof window !== "undefined") {
  token = sessionStorage.getItem(TOKEN_KEY);
  const stored = sessionStorage.getItem(PERMISSIONS_KEY);
  if (stored) {
    try {
      permissions = JSON.parse(stored) as string[];
    } catch {
      permissions = [];
    }
  }
}

export function setAuth(newToken: string, newPermissions: string[] = []): void {
  token = newToken;
  permissions = newPermissions;
  sessionStorage.setItem(TOKEN_KEY, newToken);
  sessionStorage.setItem(PERMISSIONS_KEY, JSON.stringify(newPermissions));
  notifyListeners();
}

export function clearAuth(): void {
  token = null;
  permissions = [];
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(PERMISSIONS_KEY);
  notifyListeners();
}

export function getToken(): string | null {
  return token;
}

/** Hydration-safe permission gate for components: server snapshot is false,
 * so SSR HTML matches the first client render (the sessionStorage-backed
 * hasPermission() would cause a hydration mismatch, review MVP-015). The
 * store is live: a permission granted after sign-in (AppShell refreshes the
 * list from /auth/me) shows the gated controls without a new sign-in. */
export function usePermission(code: string): boolean {
  return useSyncExternalStore(
    subscribe,
    () => hasPermission(code),
    () => false,
  );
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
      const body = (await resp.json()) as { detail?: string | { msg?: string }[] };
      if (typeof body?.detail === "string") {
        detail = body.detail;
      } else if (Array.isArray(body?.detail)) {
        detail = body.detail
          .map((d) => d?.msg ?? "")
          .filter(Boolean)
          .join("; ");
      } else if (body?.detail) {
        detail = body.detail;
      }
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
  // Store the token BEFORE /auth/me: apiFetch attaches Authorization from
  // the module token, which is null on a fresh session (gate review
  // MVP-015 P1 — login broke for every new session).
  setAuth(data.access_token);
  const me = await apiFetch<Me>("/api/v1/auth/me");
  // Store permissions WITH the token: without them every hasPermission()
  // gate in the UI (users:read, content:manage, roles:assign) stayed false.
  setAuth(data.access_token, me.permissions);
  return me;
}
