"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore } from "react";

import { clearAuth, getToken, usePermission } from "@/lib/api";
import { dictionaries } from "@/lib/i18n/dictionaries";
import { RESERVED_SECTIONS, SECTIONS } from "@/lib/sections";

const t = (key: keyof (typeof dictionaries)["ru"]) => dictionaries.ru[key] ?? key;

// Sidebar navigation groups (PlainAdmin-style collapsible sections).
const NAV_GROUPS: {
  title: string;
  items: { href: string; key: keyof (typeof dictionaries)["ru"] }[];
}[] = [
  {
    title: "Главное",
    items: [{ href: "/dashboard", key: "nav_dashboard" }],
  },
  {
    title: "CRM",
    items: [
      { href: "/leads", key: "nav_leads" },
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
      { href: "/scheduler", key: "nav_scheduler" },
    ],
  },
  {
    title: "Аналитика",
    items: [
      { href: "/reports", key: "nav_reports" },
      { href: "/ai-analytics", key: "nav_ai" },
      { href: "/compliance", key: "nav_compliance" },
    ],
  },
];

// Reserved placeholder titles in Russian (section names come from sections.ts).
const RESERVED_TITLES: Record<string, string> = {
  Translations: "AI-переводы",
};

const PAGE_TITLES: Record<string, string> = {
  "/dashboard": "Дашборд",
  "/leads": "Лиды (CRM)",
  "/users": "Пользователи и роли",
  "/teams": "Команды",
  "/funnels": "Воронки",
  "/countries": "Страны (справочник D-004)",
  "/geo": "Geo-аналитика",
  "/links": "Источники трафика (Share Links)",
  "/content": "Контент-интеллект",
  "/studio": "Студия контента",
  "/scheduler": "Планировщик публикаций",
  "/reports": "Отчёты",
  "/audience": "Аудитория",
  "/campaigns": "Кампании",
  "/compliance": "Комплаенс",
  "/ai-analytics": "AI-аналитика",
};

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

  useEffect(() => {
    if (pathname !== "/login" && !getToken()) {
      router.replace("/login");
    }
  }, [pathname, router]);

  const canAssignRoles = usePermission("roles:assign");

  if (pathname === "/login") return <>{children}</>;

  const isActive = (href: string) => {
    const [base, params] = href.split("?");
    if (pathname !== base) return false;
    if (!params) return true;
    const [key, value] = params.split("=");
    return new URLSearchParams(search).get(key) === value;
  };

  const pageTitle =
    PAGE_TITLES[pathname] ??
    SECTIONS.find((s) => isActive(s.href))?.key ??
    "nav_dashboard";
  const pageTitleText =
    pathname === "/funnels"
      ? new URLSearchParams(search).get("type") === "partner"
        ? "Воронка партнёров"
        : "Воронка клиентов"
      : (PAGE_TITLES[pathname] ??
        t(pageTitle as keyof (typeof dictionaries)["ru"]));

  const toggleGroup = (title: string) =>
    setOpenGroups((prev) => ({ ...prev, [title]: !prev[title] }));

  return (
    <div className="flex min-h-screen bg-background">
      {/* Sidebar (PlainAdmin-style dark navigation) */}
      <aside className="sticky top-0 flex h-screen w-64 shrink-0 flex-col overflow-y-auto bg-sidebar px-3 py-4">
        <div className="mb-5 px-2">
          <div className="text-lg font-bold tracking-tight text-white">
            TGI Web Admin
          </div>
          <div className="text-xs text-sidebar-foreground">
            Travel Growth Insider — CRM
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
                  <span>{group.title}</span>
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
                          className={`rounded px-6 py-1.5 text-sm transition-colors ${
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
          <div className="mt-3 mb-1 px-2 text-xs font-semibold uppercase tracking-wide text-sidebar-foreground/70">
            Зарезервировано
          </div>
          {RESERVED_SECTIONS.map((name) => (
            <Link
              key={name}
              href={`/reserved?section=${encodeURIComponent(name)}`}
              className="rounded px-3 py-1.5 text-sm text-sidebar-foreground/70 hover:bg-sidebar-accent hover:text-white"
            >
              {RESERVED_TITLES[name] ?? name}
            </Link>
          ))}
        </nav>
        {canAssignRoles && (
          <div className="mt-4 px-2 text-xs text-sidebar-foreground">
            роль: owner (roles:assign)
          </div>
        )}
        <button
          className="mt-3 w-full rounded bg-sidebar-accent px-2 py-1.5 text-sm text-white hover:bg-sidebar-primary"
          onClick={() => {
            clearAuth();
            router.replace("/login");
          }}
        >
          Выйти
        </button>
      </aside>

      {/* Content area with top header bar */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b bg-card px-6">
          <div className="text-sm font-semibold text-foreground">
            {pageTitleText}
          </div>
          <div className="flex items-center gap-3">
            <span className="rounded bg-secondary px-2 py-0.5 text-xs text-secondary-foreground">
              owner@example.com
            </span>
          </div>
        </header>
        <main className="flex-1 p-6">{children}</main>
      </div>
    </div>
  );
}
