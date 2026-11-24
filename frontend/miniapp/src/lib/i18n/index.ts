// Tiny i18n: flat dictionaries + template interpolation ("{name}" etc.).
import ru, { type Dictionary } from "./ru";
import en from "./en";

export type Locale = "ru" | "en";

const DICTIONARIES: Record<Locale, Dictionary> = { ru, en };

export const SUPPORTED_LOCALES: Locale[] = ["ru", "en"];

export function isLocale(value: string): value is Locale {
  return (SUPPORTED_LOCALES as string[]).includes(value);
}

export function t(locale: Locale, key: keyof Dictionary, vars?: Record<string, string>): string {
  let value: string = DICTIONARIES[locale][key] ?? DICTIONARIES.ru[key] ?? String(key);
  if (vars) {
    for (const [name, replacement] of Object.entries(vars)) {
      value = value.replace(`{${name}}`, replacement);
    }
  }
  return value;
}

export function formatDate(locale: Locale, iso: string): string {
  try {
    return new Intl.DateTimeFormat(locale === "ru" ? "ru-RU" : "en-US", {
      dateStyle: "medium",
      timeStyle: "short",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}
