// Thin API client for the Mini App backend (all /api/v1 endpoints).
// The bearer token lives in memory with a localStorage fallback; it is
// obtained exclusively from the server-verified initData exchange.
import { getInitData } from "./telegram";

export const API_BASE: string =
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8001";

const TOKEN_KEY = "wti_miniapp_token";

// Dev fallback (documented in MINI_APP_UX.md §3): used ONLY when Telegram
// initData is unavailable and the build-time flag is set; production
// builds must not define it.
const DEV_INIT_DATA: string = process.env.NEXT_PUBLIC_DEV_INITDATA || "";

let memoryToken: string | null = null;

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function setToken(token: string): void {
  memoryToken = token;
  try {
    window.localStorage.setItem(TOKEN_KEY, token);
  } catch {
    // localStorage may be unavailable (private mode) — memory is enough.
  }
}

export function getToken(): string | null {
  if (memoryToken) return memoryToken;
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function clearToken(): void {
  memoryToken = null;
  try {
    window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    // ignore
  }
}

/** initData for the auth exchange: Telegram first, dev string as fallback. */
export function resolveInitData(): string {
  const fromTelegram = getInitData();
  if (fromTelegram) return fromTelegram;
  return DEV_INIT_DATA;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const response = await fetch(`${API_BASE}/api/v1${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...init.headers,
    },
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      // non-JSON error body
    }
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

// --- Types (mirror backend app/schemas/miniapp.py) ---------------------------

export interface MiniAppUser {
  id: number;
  display_name: string | null;
  locale: string;
  country_code: string | null;
}

export interface AuthResponse {
  access_token: string;
  expires_at: string;
  user: MiniAppUser;
}

export interface ConsentCurrent {
  granted: boolean;
  changed_at: string | null;
}

export interface RegistrationSummary {
  current_status: string;
  status_changed_at: string | null;
  dates: Record<string, string | null>;
  loss_reasons: string[];
}

export interface MeIntent {
  intent_code: string;
  name_en: string | null;
  name_ru: string | null;
  source: string;
  created_at: string;
}

export interface Profile {
  id: number;
  locale: string;
  country_code: string | null;
  intents: MeIntent[];
  consents: Record<string, ConsentCurrent>;
  registration_summary: RegistrationSummary;
}

export interface IntentRef {
  code: string;
  name_en: string | null;
  name_ru: string | null;
}

export interface CountryRef {
  code: string;
  name_en: string;
  name_ru: string;
}

export interface ConsentRecord {
  consent_type_code: string;
  granted: boolean;
  source: string;
  created_at: string;
}

// --- Endpoints ----------------------------------------------------------------

export function exchangeInitData(initData: string): Promise<AuthResponse> {
  return request<AuthResponse>("/miniapp/auth", {
    method: "POST",
    body: JSON.stringify({ init_data: initData }),
  });
}

export function fetchProfile(): Promise<Profile> {
  return request<Profile>("/me/profile");
}

export function patchMe(payload: {
  locale?: string;
  country_code?: string;
}): Promise<{ id: number; locale: string; country_code: string | null }> {
  return request("/me", { method: "PATCH", body: JSON.stringify(payload) });
}

export function fetchIntents(): Promise<IntentRef[]> {
  return request<IntentRef[]>("/intents");
}

export function declareIntent(intentCode: string): Promise<MeIntent> {
  return request<MeIntent>("/me/intents", {
    method: "POST",
    body: JSON.stringify({ intent_code: intentCode }),
  });
}

export function requestConsultation(summary?: string): Promise<{ id: number }> {
  return request("/me/consultations", {
    method: "POST",
    body: JSON.stringify(summary ? { summary } : {}),
  });
}

export function fetchMyCountries(): Promise<CountryRef[]> {
  return request<CountryRef[]>("/me/countries");
}

export function setConsent(consentType: string, granted: boolean): Promise<ConsentRecord> {
  return request<ConsentRecord>("/me/consents", {
    method: "POST",
    body: JSON.stringify({ consent_type: consentType, granted }),
  });
}
