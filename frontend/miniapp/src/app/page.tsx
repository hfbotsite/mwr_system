"use client";

// Home: greeting + summary (current intents, brief registration status)
// + a grid linking to all other sections.
import Link from "next/link";
import {
  BadgeDollarSign,
  Briefcase,
  CircleHelp,
  CreditCard,
  Languages,
  ListChecks,
  MessageSquareText,
  Plane,
  Sparkles,
} from "lucide-react";

import { useApp } from "@/components/app-provider";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { formatDate, type Locale } from "@/lib/i18n";

const SECTIONS = [
  { href: "/travel", labelKey: "nav_travel", icon: Plane },
  { href: "/travel-advantage", labelKey: "travel_advantage_title", icon: Sparkles },
  { href: "/membership", labelKey: "membership_title", icon: CreditCard },
  { href: "/income", labelKey: "income_title", icon: BadgeDollarSign },
  { href: "/business", labelKey: "business_title", icon: Briefcase },
  { href: "/faq", labelKey: "nav_faq", icon: CircleHelp },
  { href: "/consultation", labelKey: "consultation_title", icon: MessageSquareText },
  { href: "/interests", labelKey: "nav_interests", icon: ListChecks },
  { href: "/settings", labelKey: "settings_title", icon: Languages },
] as const;

function statusKey(status: string) {
  const mapping: Record<string, "status_not_started" | "status_link_sent" | "status_awaiting_confirmation" | "status_registration_confirmed" | "status_active_membership_confirmed" | "status_rejected" | "status_needs_review"> = {
    not_started: "status_not_started",
    link_sent: "status_link_sent",
    awaiting_confirmation: "status_awaiting_confirmation",
    registration_confirmed: "status_registration_confirmed",
    active_membership_confirmed: "status_active_membership_confirmed",
    rejected: "status_rejected",
    needs_review: "status_needs_review",
  };
  return mapping[status] ?? "status_not_started";
}

function intentName(
  intent: { intent_code: string; name_ru: string | null; name_en: string | null },
  locale: Locale
) {
  return (locale === "ru" ? intent.name_ru : intent.name_en) ?? intent.intent_code;
}

export default function HomePage() {
  const { user, profile, locale, t } = useApp();
  if (!profile) return null;
  const name = user?.display_name ?? "";
  const summary = profile.registration_summary;

  return (
    <div className="flex flex-col gap-4">
      <header>
        <p className="text-xs uppercase tracking-wide text-muted-foreground">
          {t("brand")}
        </p>
        <h1 className="text-2xl font-semibold">
          {name ? t("home_greeting", { name }) : t("home_greeting_generic")}
        </h1>
        <p className="text-sm text-muted-foreground">{t("tagline")}</p>
      </header>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("home_intents_title")}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          {profile.intents.length === 0 ? (
            <p className="text-sm text-muted-foreground">{t("home_intents_empty")}</p>
          ) : (
            profile.intents.map((intent) => (
              <Badge key={intent.intent_code} variant="secondary">
                {intentName(intent, locale)}
              </Badge>
            ))
          )}
          <Link href="/interests" className="w-full text-sm text-primary underline-offset-4 hover:underline">
            {t("home_intents_hint")}
          </Link>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("home_status_title")}</CardTitle>
          <CardDescription>
            {t(statusKey(summary.current_status))}
            {summary.status_changed_at
              ? ` · ${formatDate(locale, summary.status_changed_at)}`
              : ""}
          </CardDescription>
        </CardHeader>
      </Card>

      <section>
        <h2 className="mb-2 text-sm font-medium text-muted-foreground">
          {t("home_sections_title")}
        </h2>
        <div className="grid grid-cols-3 gap-2">
          {SECTIONS.map((section) => {
            const Icon = section.icon;
            return (
              <Link
                key={section.href}
                href={section.href}
                className="flex flex-col items-center gap-1.5 rounded-xl border bg-card p-3 text-center text-xs text-card-foreground transition-colors hover:bg-accent"
              >
                <Icon className="size-5" aria-hidden />
                {t(section.labelKey)}
              </Link>
            );
          })}
        </div>
      </section>
    </div>
  );
}
