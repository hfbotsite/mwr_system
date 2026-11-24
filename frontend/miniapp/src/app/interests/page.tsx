"use client";

// My Interests: the five-intent reference with the user's current intents
// marked. Tapping an unselected intent fixes it via POST /me/intents
// (self-declaration, source='mini_app'). Un-selecting a fixed intent is a
// backend capability that does not exist yet (user_intents is current-state
// upsert) — the newest choice always wins.
import { useEffect, useState } from "react";

import { useApp } from "@/components/app-provider";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  declareIntent,
  fetchIntents,
  type IntentRef,
} from "@/lib/api";

export default function InterestsPage() {
  const { profile, refreshProfile, locale, t } = useApp();
  const [intents, setIntents] = useState<IntentRef[]>([]);
  const [pendingCode, setPendingCode] = useState<string | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    fetchIntents()
      .then(setIntents)
      .catch(() => setError(true));
  }, []);

  const currentCodes = new Set(profile?.intents.map((item) => item.intent_code) ?? []);

  async function choose(code: string) {
    setPendingCode(code);
    setError(false);
    try {
      await declareIntent(code);
      await refreshProfile();
    } catch {
      setError(true);
    } finally {
      setPendingCode(null);
    }
  }

  function name(intent: IntentRef) {
    return (locale === "ru" ? intent.name_ru : intent.name_en) ?? intent.code;
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl">{t("interests_title")}</CardTitle>
        <CardDescription>{t("interests_description")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {intents.map((intent) => {
          const selected = currentCodes.has(intent.code);
          return (
            <div
              key={intent.code}
              className="flex items-center justify-between gap-3 rounded-lg border px-3 py-2"
            >
              <div className="flex items-center gap-2">
                <span className="text-sm">{name(intent)}</span>
                {selected ? (
                  <Badge variant="secondary">{t("interests_selected_badge")}</Badge>
                ) : null}
              </div>
              {selected ? null : (
                <Button
                  size="sm"
                  variant="outline"
                  disabled={pendingCode !== null}
                  onClick={() => void choose(intent.code)}
                >
                  {t("interests_mark")}
                </Button>
              )}
            </div>
          );
        })}
        {error ? <p className="text-sm text-destructive">{t("common_error")}</p> : null}
      </CardContent>
    </Card>
  );
}
