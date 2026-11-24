"use client";

// Language & Country: locale switch (PATCH /me), country picker from the
// approved-for-promotion reference (GET /me/countries → PATCH /me) and the
// privacy block with consent toggles (append-only POST /me/consents —
// withdrawal always works, ТЗ §7.2-16).
import { useEffect, useState } from "react";

import { useApp } from "@/components/app-provider";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import {
  fetchMyCountries,
  patchMe,
  setConsent,
  type CountryRef,
} from "@/lib/api";
import { formatDate, type Locale } from "@/lib/i18n";

const CONSENT_TYPES = ["marketing_messages", "data_processing"] as const;
const CONSENT_LABEL_KEYS = {
  marketing_messages: "consent_marketing_messages",
  data_processing: "consent_data_processing",
} as const;

export default function SettingsPage() {
  const { profile, refreshProfile, locale, setLocale, t } = useApp();
  const [countries, setCountries] = useState<CountryRef[]>([]);
  const [countryChoice, setCountryChoice] = useState<string | null>(null);
  const [countryMessage, setCountryMessage] = useState<string | null>(null);
  const [localeMessage, setLocaleMessage] = useState<string | null>(null);
  const [consentBusy, setConsentBusy] = useState<string | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    fetchMyCountries()
      .then(setCountries)
      .catch(() => setError(true));
  }, []);

  // The select shows the newest confirmed choice, falling back to the
  // profile value — derived, no syncing effect needed.
  const country = countryChoice ?? profile?.country_code ?? "";

  async function changeLocale(next: Locale) {
    setError(false);
    try {
      await patchMe({ locale: next });
      setLocale(next);
      setLocaleMessage(t("settings_locale_saved"));
    } catch {
      setError(true);
    }
  }

  async function changeCountry(code: string) {
    setCountryMessage(null);
    setError(false);
    try {
      await patchMe({ country_code: code });
      await refreshProfile();
      setCountryChoice(code);
      setCountryMessage(t("settings_country_saved"));
    } catch {
      setError(true);
    }
  }

  async function toggleConsent(consentType: string, granted: boolean) {
    setConsentBusy(consentType);
    setError(false);
    try {
      await setConsent(consentType, granted);
      await refreshProfile();
    } catch {
      setError(true);
    } finally {
      setConsentBusy(null);
    }
  }

  const consents = profile?.consents ?? {};

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-xl font-semibold">{t("settings_title")}</h1>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("settings_language_label")}</CardTitle>
        </CardHeader>
        <CardContent className="flex items-center gap-2">
          <Button
            variant={locale === "ru" ? "default" : "outline"}
            size="sm"
            onClick={() => void changeLocale("ru")}
          >
            Русский
          </Button>
          <Button
            variant={locale === "en" ? "default" : "outline"}
            size="sm"
            onClick={() => void changeLocale("en")}
          >
            English
          </Button>
          {localeMessage ? (
            <span className="text-xs text-muted-foreground">{localeMessage}</span>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("settings_country_label")}</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          <Select value={country} onValueChange={(value) => void changeCountry(value)}>
            <SelectTrigger className="w-full">
              <SelectValue placeholder={t("settings_country_placeholder")} />
            </SelectTrigger>
            <SelectContent>
              {countries.map((item) => (
                <SelectItem key={item.code} value={item.code}>
                  {locale === "ru" ? item.name_ru : item.name_en}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {countryMessage ? (
            <span className="text-xs text-muted-foreground">{countryMessage}</span>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t("settings_privacy_title")}</CardTitle>
          <CardDescription>{t("settings_privacy_hint")}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {CONSENT_TYPES.map((consentType) => {
            const current = consents[consentType];
            return (
              <div
                key={consentType}
                className="flex items-center justify-between gap-4"
              >
                <div className="flex flex-col">
                  <Label htmlFor={`settings-${consentType}`} className="text-sm">
                    {t(CONSENT_LABEL_KEYS[consentType])}
                  </Label>
                  <span className="text-xs text-muted-foreground">
                    {current?.changed_at
                      ? t("consent_changed_at", {
                          time: formatDate(locale, current.changed_at),
                        })
                      : t("consent_not_set")}
                  </span>
                </div>
                <Switch
                  id={`settings-${consentType}`}
                  checked={current?.granted ?? false}
                  disabled={consentBusy === consentType}
                  onCheckedChange={(checked) =>
                    void toggleConsent(consentType, checked)
                  }
                />
              </div>
            );
          })}
        </CardContent>
      </Card>

      {error ? <p className="text-sm text-destructive">{t("common_error")}</p> : null}
    </div>
  );
}
