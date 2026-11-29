"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useSyncExternalStore } from "react";

import { clearAuth, getToken, hasPermission } from "@/lib/api";
import { dictionaries, type Locale } from "@/lib/i18n/dictionaries";
import { RESERVED_SECTIONS, SECTIONS } from "@/lib/sections";

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const locale: Locale = "ru";
  const t = (key: keyof typeof dictionaries.ru) => dictionaries[locale][key] ?? key;
  // Permission gates read sessionStorage (client-only) — render them after
  // mount so server HTML and the first client render match (hydration).
  const mounted = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );

  useEffect(() => {
    if (pathname !== "/login" && !getToken()) {
      router.replace("/login");
    }
  }, [pathname, router]);

  if (pathname === "/login") return <>{children}</>;

  return (
    <div className="flex min-h-screen">
      <aside className="w-60 shrink-0 border-r bg-background p-4">
        <div className="mb-4 text-lg font-semibold">TGI Web Admin</div>
        <nav className="flex flex-col gap-1 text-sm">
          {SECTIONS.map((s) => (
            <Link
              key={s.href}
              href={s.href}
              className={`rounded px-2 py-1 hover:bg-accent ${
                pathname === s.href ? "bg-accent font-medium" : ""
              }`}
            >
              {t(s.key)}
            </Link>
          ))}
          <div className="mt-3 mb-1 text-xs uppercase tracking-wide text-muted-foreground">
            Reserved
          </div>
          {RESERVED_SECTIONS.map((name) => (
            <Link
              key={name}
              href={`/reserved?section=${encodeURIComponent(name)}`}
              className="rounded px-2 py-1 text-muted-foreground hover:bg-accent"
            >
              {name}
            </Link>
          ))}
        </nav>
        {mounted && hasPermission("roles:assign") && (
          <div className="mt-4 text-xs text-muted-foreground">owner: roles:assign</div>
        )}
        <button
          className="mt-4 w-full rounded border px-2 py-1 text-sm hover:bg-accent"
          onClick={() => {
            clearAuth();
            router.replace("/login");
          }}
        >
          Выйти
        </button>
      </aside>
      <main className="flex-1 p-6">{children}</main>
    </div>
  );
}
