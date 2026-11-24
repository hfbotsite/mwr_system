"use client";

// App shell: gate screens (loading / telegram-required / error) and the
// bottom navigation; the consent dialog is mounted once auth is ready.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { CircleHelp, House, Plane, Settings, Star } from "lucide-react";

import { useApp } from "@/components/app-provider";
import { ConsentDialog } from "@/components/consent-dialog";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { href: "/", labelKey: "nav_home", icon: House },
  { href: "/travel", labelKey: "nav_travel", icon: Plane },
  { href: "/interests", labelKey: "nav_interests", icon: Star },
  { href: "/faq", labelKey: "nav_faq", icon: CircleHelp },
  { href: "/settings", labelKey: "nav_settings", icon: Settings },
] as const;

function BottomNav() {
  const pathname = usePathname();
  const { t } = useApp();
  return (
    <nav className="fixed inset-x-0 bottom-0 z-40 border-t bg-background/95 backdrop-blur supports-[backdrop-filter]:bg-background/75">
      <div className="mx-auto flex w-full max-w-md">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active =
            item.href === "/"
              ? pathname === "/"
              : pathname.startsWith(item.href);
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "flex flex-1 flex-col items-center gap-0.5 py-2 text-xs",
                active ? "text-primary" : "text-muted-foreground"
              )}
            >
              <Icon className="size-5" aria-hidden />
              {t(item.labelKey)}
            </Link>
          );
        })}
      </div>
    </nav>
  );
}

function StatusScreen({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-3 px-6 text-center">
      {children}
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { status, errorDetail, t, retry } = useApp();

  if (status === "telegram-required") {
    return (
      <StatusScreen>
        <p className="text-lg font-semibold">{t("telegram_required_title")}</p>
        <p className="text-sm text-muted-foreground">
          {t("telegram_required_body")}
        </p>
      </StatusScreen>
    );
  }

  if (status === "error") {
    return (
      <StatusScreen>
        <p className="text-sm text-muted-foreground">
          {errorDetail ?? t("common_error")}
        </p>
        <Button onClick={retry} variant="outline">
          {t("common_retry")}
        </Button>
      </StatusScreen>
    );
  }

  if (status !== "ready") {
    return (
      <StatusScreen>
        <p className="text-sm text-muted-foreground">{t("common_loading")}</p>
      </StatusScreen>
    );
  }

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-md flex-col">
      <main className="flex-1 px-4 pb-24 pt-4">
        {children}
        <ConsentDialog />
      </main>
      <BottomNav />
    </div>
  );
}
