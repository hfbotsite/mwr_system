"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore } from "react";

import { apiFetch, clearAuth, getToken, setAuth, usePermission, type Me } from "@/lib/api";
import { dictionaries } from "@/lib/i18n/dictionaries";

const t = (key: keyof (typeof dictionaries)["ru"]) => dictionaries.ru[key] ?? key;

// Sidebar navigation groups (PlainAdmin-style collapsible sections).
// Minimal inline stroke icons per group (no icon package dependency).
const GROUP_ICONS: Record<string, string> = {
  Главное: "M3 10.5 12 3l9 7.5M5 9.5V21h14V9.5",
  CRM: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75",
  География: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM3 12h18M12 3a15 15 0 0 1 0 18 15 15 0 0 1 0-18",
  Маркетинг: "M3 11l18-7-7 18-2.5-7.5L3 11Z",
  Контент: "M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6ZM14 2v6h6M9 13h6M9 17h6",
  Аналитика: "M4 20V10M10 20V4M16 20v-7M22 20H2",
};
const NAV_GROUPS: {
  title: string;
  items: { href: string; key: keyof (typeof dictionaries)["ru"] }[];
}[] = [
  {
    title: "Главное",
    items: [
      { href: "/dashboard", key: "nav_dashboard" },
      { href: "/scheduler", key: "nav_scheduler" },
    ],
  },
  {
    title: "CRM",
    items: [
      { href: "/leads", key: "nav_leads" },
      { href: "/consultations", key: "nav_consultations" },
      { href: "/users", key: "nav_users" },
      { href: "/teams", key: "nav_teams" },
      { href: "/funnels?type=customer", key: "nav_customer_funnel" },
      { href: "/funnels?type=partner", key: "nav_partner_funnel" },
    ],
  },
  {
    title: "География",
    items: [
      { href: "/countries", key: "nav_countries" },
      { href: "/geo", key: "nav_geo" },
    ],
  },
  {
    title: "Маркетинг",
    items: [
      { href: "/links", key: "nav_links" },
      { href: "/campaigns", key: "nav_campaigns" },
      { href: "/audience", key: "nav_audience" },
    ],
  },
  {
    title: "Контент",
    items: [
      { href: "/content", key: "nav_content" },
      { href: "/studio", key: "nav_studio" },
      { href: "/ai-publishing", key: "nav_ai_publishing" },
    ],
  },
  {
    title: "Аналитика",
    items: [
      { href: "/translations", key: "nav_translations" },
      { href: "/reports", key: "nav_reports" },
      { href: "/compliance", key: "nav_compliance" },
    ],
  },
];

// Reserved placeholder titles in Russian (section names come from sections.ts).
export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();

  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>(() =>
    Object.fromEntries(NAV_GROUPS.map((g) => [g.title, true])),
  );
  // Query string tracked in an effect (hydration-safe): two nav items can
  // share a pathname (/funnels?type=customer|partner) — the active one is
  // decided by the query, so both must not highlight at once.
  // Query string for query-aware nav items (/funnels?type=...): Next.js
  // re-runs this store on pushState navigations (hydration-safe: server
  // snapshot is empty until mounted).
  const search = useSyncExternalStore(
    (cb) => {
      window.addEventListener("popstate", cb);
      return () => window.removeEventListener("popstate", cb);
    },
    () => window.location.search,
    () => "",
  );

  // The token lives in sessionStorage, which server rendering cannot read.
  // The shell and its pages are shown only after the sign-in check has run:
  // otherwise the server HTML hands the admin frame to every anonymous
  // visitor whenever scripts are slow to load.
  const [signedIn, setSignedIn] = useState(false);
  const [account, setAccount] = useState<string | null>(null);

  useEffect(() => {
    if (pathname !== "/login" && !getToken()) {
      router.replace("/login");
      return;
    }
    setSignedIn(true);
  }, [pathname, router]);

  useEffect(() => {
    if (!signedIn || pathname === "/login") return;
    apiFetch<Me>("/api/v1/auth/me")
      .then((me) => {
        setAccount(me.email ?? me.display_name);
        // The permission list saved at sign-in may be outdated (a permission
        // granted later must show its controls without a new sign-in).
        const current = getToken();
        if (current) setAuth(current, me.permissions);
      })
      .catch(() => undefined);
  }, [signedIn, pathname]);

  const canAssignRoles = usePermission("roles:assign");

  if (pathname === "/login") return <>{children}</>;
  // Shown until the sign-in check has run; scripts normally replace it at
  // once. When they are slow or blocked, it still leads the visitor to /login
  // instead of leaving an empty page.
  if (!signedIn) {
    return (
      <div className="flex min-h-screen items-center justify-center p-6 text-sm text-muted-foreground">
        <a className="text-primary underline" href="/login">
          {t("auth_signin_pending")}
        </a>
      </div>
    );
  }

  const isActive = (href: string) => {
    const [base, params] = href.split("?");
    if (pathname !== base) return false;
    if (!params) return true;
    const [key, value] = params.split("=");
    return new URLSearchParams(search).get(key) === value;
  };

  const toggleGroup = (title: string) =>
    setOpenGroups((prev) => ({ ...prev, [title]: !prev[title] }));

  return (
    <div className="flex min-h-screen bg-background">
      {/* Sidebar (PlainAdmin-style dark navigation) */}
      <aside className="sticky top-0 flex h-screen w-64 shrink-0 flex-col overflow-y-auto bg-sidebar px-3 py-4">
        <div className="mb-5 px-2">
          <div className="text-lg font-bold tracking-tight text-white">
            World Travel Insider
          </div>
          <div className="text-xs text-sidebar-foreground">
            CRM admin panel
          </div>
        </div>
        <nav className="flex flex-1 flex-col gap-1">
          {NAV_GROUPS.map((group) => {
            const hasActive = group.items.some((i) => isActive(i.href));
            const open = openGroups[group.title] ?? hasActive;
            return (
              <div key={group.title}>
                <button
                  onClick={() => toggleGroup(group.title)}
                  className={`flex w-full items-center justify-between rounded px-2 py-1.5 text-xs font-semibold uppercase tracking-wide transition-colors ${
                    hasActive
                      ? "text-white"
                      : "text-sidebar-foreground hover:text-white"
                  }`}
                >
                  <span className="flex items-center gap-1.5">
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="h-3.5 w-3.5">
                      <path d={GROUP_ICONS[group.title] ?? ""} />
                    </svg>
                    {group.title}
                  </span>
                  <span
                    className={`text-[10px] transition-transform ${open ? "rotate-180" : ""}`}
                  >
                    ▾
                  </span>
                </button>
                {open && (
                  <div className="mt-0.5 flex flex-col gap-0.5">
                    {group.items.map((item) => {
                      const active = isActive(item.href);
                      return (
                        <Link
                          key={item.href}
                          href={item.href}
                          className={`rounded px-9 py-1.5 text-sm transition-colors ${
                            active
                              ? "bg-sidebar-primary font-medium text-white"
                              : "text-sidebar-foreground hover:bg-sidebar-accent hover:text-white"
                          }`}
                        >
                          {t(item.key)}
                        </Link>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </nav>

      </aside>

      {/* Content area with top header bar */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-end border-b bg-card px-6">
          <div className="flex items-center gap-3">
            {account && (
              <span className="rounded bg-secondary px-2 py-0.5 text-xs text-secondary-foreground">
                {account}
              </span>
            )}
            {canAssignRoles && (
              <span className="text-xs text-muted-foreground">
                роль: owner (roles:assign)
              </span>
            )}
            <button
              className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
              onClick={() => {
                clearAuth();
                router.replace("/login");
              }}
            >
              Выйти
            </button>
          </div>
        </header>
        <main className="flex-1 p-6">{children}</main>
      </div>
    </div>
  );
}
