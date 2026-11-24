"use client";

// App-wide context: initData auth at startup, profile, locale, i18n.
// Security model (AGENTS.md): the token comes ONLY from the server-verified
// initData exchange; without Telegram (and without the dev fallback string)
// the app shows the "Open via Telegram" screen.
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import {
  ApiError,
  exchangeInitData,
  fetchProfile,
  resolveInitData,
  setToken,
  type MiniAppUser,
  type Profile,
} from "@/lib/api";
import { getWebApp } from "@/lib/telegram";
import { t as translate, type Locale } from "@/lib/i18n";

export type AuthStatus =
  | "loading"
  | "ready"
  | "telegram-required"
  | "error";

interface AppContextValue {
  status: AuthStatus;
  errorDetail: string | null;
  user: MiniAppUser | null;
  profile: Profile | null;
  locale: Locale;
  t: (key: Parameters<typeof translate>[1], vars?: Record<string, string>) => string;
  refreshProfile: () => Promise<void>;
  setLocale: (locale: Locale) => void;
  retry: () => void;
}

const AppContext = createContext<AppContextValue | null>(null);

export function useApp(): AppContextValue {
  const context = useContext(AppContext);
  if (!context) {
    throw new Error("useApp must be used within AppProvider");
  }
  return context;
}

class TelegramRequired extends Error {}

export function AppProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [user, setUser] = useState<MiniAppUser | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);

  const loadProfile = useCallback(async () => {
    const fresh = await fetchProfile();
    setProfile(fresh);
  }, []);

  /** Exchange initData for a session and load the profile.
   * The resulting token is memory-only (no localStorage): every boot
   * re-exchanges initData. Every setState happens after an await boundary. */
  const runAuth = useCallback(
    async (initData: string) => {
      try {
        const auth = await exchangeInitData(initData);
        setToken(auth.access_token);
        setUser(auth.user);
        await loadProfile();
        setStatus("ready");
      } catch (error) {
        setErrorDetail(
          error instanceof ApiError ? error.message : "network error"
        );
        setStatus("error");
      }
    },
    [loadProfile]
  );

  const authenticate = useCallback(async () => {
    setStatus("loading");
    setErrorDetail(null);
    const webApp = getWebApp();
    webApp?.ready();
    webApp?.expand();
    const initData = resolveInitData();
    if (!initData) {
      setStatus("telegram-required");
      return;
    }
    await runAuth(initData);
  }, [runAuth]);

  useEffect(() => {
    // Startup boot: resolve initData (an external system — Telegram SDK)
    // and continue asynchronously; setState only in the promise callbacks.
    let cancelled = false;
    const boot = async () => {
      const webApp = getWebApp();
      webApp?.ready();
      webApp?.expand();
      const initData = resolveInitData();
      if (!initData) throw new TelegramRequired();
      return initData;
    };
    boot()
      .then((initData) => {
        if (!cancelled) return runAuth(initData);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setErrorDetail(
          error instanceof ApiError
            ? error.message
            : error instanceof TelegramRequired
              ? null
              : "network error"
        );
        setStatus(
          error instanceof TelegramRequired ? "telegram-required" : "error"
        );
      });
    return () => {
      cancelled = true;
    };
  }, [runAuth]);

  const locale: Locale = profile?.locale === "en" ? "en" : "ru";

  const t = useCallback(
    (key: Parameters<typeof translate>[1], vars?: Record<string, string>) =>
      translate(locale, key, vars),
    [locale]
  );

  const setLocale = useCallback((next: Locale) => {
    setProfile((current) => (current ? { ...current, locale: next } : current));
  }, []);

  const refreshProfile = useCallback(async () => {
    await loadProfile();
  }, [loadProfile]);

  const value = useMemo<AppContextValue>(
    () => ({
      status,
      errorDetail,
      user,
      profile,
      locale,
      t,
      refreshProfile,
      setLocale,
      retry: () => void authenticate(),
    }),
    [status, errorDetail, user, profile, locale, t, refreshProfile, setLocale, authenticate]
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}
