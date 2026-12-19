"use client";

// D-079 (owner, 19.12.2026): the AI publishing conveyor — n8n-style
// blocks over the existing Studio machinery. The owner only toggles the
// pipeline and edits the source registry; the daily run needs nobody.

import { useCallback, useEffect, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

interface Settings {
  enabled: boolean;
  publish_from_local: string;
  publish_to_local: string;
  diversity_days: number;
  planned_at_utc?: string | null;
}
interface Source {
  id: number;
  kind: string;
  handle: string;
  label?: string | null;
  language?: string | null;
  usage_mode: string;
  enabled: boolean;
  note?: string | null;
}
interface RunStep {
  step: string;
  status: string;
  detail?: string | null;
}
interface Run {
  id: number;
  run_date: string;
  trigger: string;
  status: string;
  topic?: string | null;
  detail?: string | null;
  error?: string | null;
  steps: RunStep[];
}

const STEPS = [
  ["topic", "Тема дня"],
  ["source", "Сбор материала"],
  ["generate", "AI-генерация"],
  ["media", "Медиа"],
  ["publish", "Публикации RU+EN"],
  ["deliver", "Доставка"],
] as const;

const STATUS_RU: Record<string, string> = {
  running: "выполняется",
  success: "успех",
  failed: "ошибка",
  skipped: "пропущено",
  ok: "ок",
  error: "ошибка",
};

const USAGE_RU: Record<string, string> = {
  text_media: "текст + медиа",
  text_only: "только текст",
  media_only: "только медиа",
};

export default function AiPublishingPage() {
  const canManage = usePermission("ai_pipeline:manage");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [sources, setSources] = useState<Source[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // new-source form
  const [form, setForm] = useState({
    kind: "telegram",
    handle: "",
    label: "",
    language: "ru",
    usage_mode: "text_media",
  });

  const load = useCallback(async () => {
    try {
      const [s, src, r] = await Promise.all([
        apiFetch<Settings>("/api/v1/ai-pipeline/settings"),
        apiFetch<Source[]>("/api/v1/ai-pipeline/sources"),
        apiFetch<Run[]>("/api/v1/ai-pipeline/runs?limit=20"),
      ]);
      setSettings(s);
      setSources(src);
      setRuns(r);
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "ошибка загрузки");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function patchSettings(payload: Partial<Settings>) {
    setBusy(true);
    try {
      const s = await apiFetch<Settings>("/api/v1/ai-pipeline/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      setSettings(s);
      setMessage(null);
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusy(false);
    }
  }

  async function addSource() {
    if (!form.handle.trim()) return;
    setBusy(true);
    try {
      await apiFetch("/api/v1/ai-pipeline/sources", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          kind: form.kind,
          handle: form.handle.trim(),
          label: form.label.trim() || null,
          language: form.language,
          usage_mode: form.usage_mode,
          enabled: true,
        }),
      });
      setForm({ ...form, handle: "", label: "" });
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusy(false);
    }
  }

  async function toggleSource(s: Source) {
    setBusy(true);
    try {
      await apiFetch(`/api/v1/ai-pipeline/sources/${s.id}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...s, enabled: !s.enabled }),
      });
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusy(false);
    }
  }

  async function deleteSource(id: number) {
    setBusy(true);
    try {
      await apiFetch(`/api/v1/ai-pipeline/sources/${id}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusy(false);
    }
  }

  async function runNow() {
    setBusy(true);
    setMessage("Конвейер выполняется (тема → сбор → генерация → медиа → публикации → доставка)…");
    try {
      const run = await apiFetch<Run>("/api/v1/ai-pipeline/run", { method: "POST" });
      setMessage(
        run.status === "success"
          ? `Готово: пост опубликован (категория: ${run.topic ?? "—"}).`
          : `Прогон завершён со статусом «${STATUS_RU[run.status] ?? run.status}»: ${run.error ?? run.detail ?? "—"}`,
      );
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusy(false);
    }
  }

  const lastRun = runs.find((r) => r.status === "success") ?? runs[0];
  const stepStatus = (step: string) => {
    if (!lastRun) return null;
    const s = lastRun.steps.find((x) => x.step === step);
    return s ? s.status : null;
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">AI публикация — конвейер</h1>
        {canManage && (
          <button
            className="rounded-full bg-primary px-4 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            disabled={busy}
            onClick={() => void runNow()}
          >
            Выполнить сейчас
          </button>
        )}
      </div>
      {message && (
        <div className="rounded border bg-muted/40 p-2 text-sm">{message}</div>
      )}

      {/* Переключатель и расписание */}
      {settings && (
        <section className="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-sm font-medium">
              <input
                type="checkbox"
                className="h-4 w-4"
                checked={settings.enabled}
                disabled={busy || !canManage}
                onChange={(e) => void patchSettings({ enabled: e.target.checked })}
              />
              Конвейер включён (пост раз в сутки в оба канала без вашего участия)
            </label>
            <span className="text-xs text-muted-foreground">
              {settings.planned_at_utc
                ? `сегодня запланировано: ${new Date(settings.planned_at_utc).toLocaleString("ru-RU")}`
                : "момент запуска планируется при включённом конвейере"}
            </span>
          </div>
          <div className="flex flex-wrap items-end gap-3 text-sm">
            <label className="flex flex-col gap-1">
              <span className="text-muted-foreground">Публикация с (МСК)</span>
              <input
                type="time"
                className="rounded border px-2 py-1"
                value={settings.publish_from_local}
                disabled={busy || !canManage}
                onChange={(e) =>
                  void patchSettings({ publish_from_local: e.target.value })
                }
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-muted-foreground">до (МСК)</span>
              <input
                type="time"
                className="rounded border px-2 py-1"
                value={settings.publish_to_local}
                disabled={busy || !canManage}
                onChange={(e) =>
                  void patchSettings({ publish_to_local: e.target.value })
                }
              />
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-muted-foreground">
                Антиповтор (дней, источник/материал)
              </span>
              <input
                type="number"
                min={1}
                max={365}
                className="w-24 rounded border px-2 py-1"
                value={settings.diversity_days}
                disabled={busy || !canManage}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  if (v >= 1 && v <= 365) void patchSettings({ diversity_days: v });
                }}
              />
            </label>
            <span className="text-xs text-muted-foreground">
              Внутри диапазона выбирается случайный момент; доставку дополнительно
              ограничивают окна каналов.
            </span>
          </div>
        </section>
      )}

      {/* Блоки конвейера */}
      <section className="space-y-2 rounded-lg border bg-card p-4 shadow-sm">
        <h2 className="font-semibold">Конвейер (последний прогон)</h2>
        <div className="flex flex-wrap gap-2 text-sm">
          {STEPS.map(([key, label], index) => {
            const st = stepStatus(key);
            const color =
              st === "ok"
                ? "bg-green-500/15 text-green-700 dark:text-green-400"
                : st === "error"
                  ? "bg-red-500/15 text-red-700 dark:text-red-400"
                  : st === "skipped"
                    ? "bg-amber-500/15 text-amber-700 dark:text-amber-400"
                    : "bg-muted text-muted-foreground";
            return (
              <div key={key} className="flex items-center gap-2">
                {index > 0 && <span className="text-muted-foreground">→</span>}
                <span
                  className={`rounded-full px-3 py-1 ${color}`}
                  title={
                    lastRun?.steps.find((x) => x.step === key)?.detail ?? undefined
                  }
                >
                  {label}
                  {st ? `: ${STATUS_RU[st] ?? st}` : ": нет данных"}
                </span>
              </div>
            );
          })}
        </div>
        {lastRun && (
          <div className="text-xs text-muted-foreground">
            Последний прогон #{lastRun.id}: {lastRun.run_date} (
            {lastRun.trigger === "manual" ? "вручную" : "по расписанию"}),{" "}
            {STATUS_RU[lastRun.status] ?? lastRun.status}
            {lastRun.topic ? `, категория: ${lastRun.topic}` : ""}
            {lastRun.error ? ` — ${lastRun.error}` : ""}
          </div>
        )}
      </section>

      {/* Источники */}
      <section className="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
        <h2 className="font-semibold">Источники (одобренные вами)</h2>
        <p className="text-xs text-muted-foreground">
          Конвейер использует только включённые источники из этого реестра.
          Медиа из одобренного источника получает подтверждение прав
          автоматически (D-079).
        </p>
        {sources.length > 0 && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Тип</th>
                <th className="py-2">Канал / профиль</th>
                <th className="py-2">Название</th>
                <th className="py-2">Язык</th>
                <th className="py-2">Использование</th>
                <th className="py-2">Вкл.</th>
                {canManage && <th className="py-2">Удалить</th>}
              </tr>
            </thead>
            <tbody>
              {sources.map((s) => (
                <tr key={s.id} className="border-b">
                  <td className="py-2">{s.kind}</td>
                  <td className="py-2 font-medium">{s.handle}</td>
                  <td className="py-2">{s.label ?? "—"}</td>
                  <td className="py-2">{(s.language ?? "—").toUpperCase()}</td>
                  <td className="py-2">{USAGE_RU[s.usage_mode] ?? s.usage_mode}</td>
                  <td className="py-2">
                    {canManage ? (
                      <button
                        className={`rounded-full px-2 py-0.5 text-xs ${
                          s.enabled
                            ? "bg-green-500/15 text-green-700 dark:text-green-400"
                            : "bg-muted text-muted-foreground"
                        }`}
                        disabled={busy}
                        onClick={() => void toggleSource(s)}
                      >
                        {s.enabled ? "вкл" : "выкл"}
                      </button>
                    ) : s.enabled ? (
                      "вкл"
                    ) : (
                      "выкл"
                    )}
                  </td>
                  {canManage && (
                    <td className="py-2">
                      <button
                        className="rounded bg-destructive/20 px-2 py-0.5 text-xs text-destructive hover:bg-destructive/30"
                        disabled={busy}
                        onClick={() => void deleteSource(s.id)}
                      >
                        ✕
                      </button>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {canManage && (
          <div className="flex flex-wrap items-end gap-2 text-sm">
            <select
              className="rounded border px-2 py-1"
              value={form.kind}
              onChange={(e) => setForm({ ...form, kind: e.target.value })}
            >
              <option value="telegram">Telegram-канал</option>
              <option value="instagram">Instagram</option>
              <option value="rss">RSS</option>
              <option value="manual">Свои заготовки</option>
            </select>
            <input
              className="w-48 rounded border px-2 py-1"
              placeholder="@канал"
              value={form.handle}
              onChange={(e) => setForm({ ...form, handle: e.target.value })}
            />
            <input
              className="w-56 rounded border px-2 py-1"
              placeholder="Название (для журнала)"
              value={form.label}
              onChange={(e) => setForm({ ...form, label: e.target.value })}
            />
            <select
              className="rounded border px-2 py-1"
              value={form.language}
              onChange={(e) => setForm({ ...form, language: e.target.value })}
            >
              <option value="ru">ru</option>
              <option value="en">en</option>
            </select>
            <select
              className="rounded border px-2 py-1"
              value={form.usage_mode}
              onChange={(e) => setForm({ ...form, usage_mode: e.target.value })}
            >
              <option value="text_media">текст + медиа</option>
              <option value="text_only">только текст</option>
              <option value="media_only">только медиа</option>
            </select>
            <button
              className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
              disabled={busy || !form.handle.trim()}
              onClick={() => void addSource()}
            >
              Добавить источник
            </button>
          </div>
        )}
      </section>

      {/* Журнал прогонов */}
      <section className="space-y-2 rounded-lg border bg-card p-4 shadow-sm">
        <h2 className="font-semibold">Журнал прогонов</h2>
        {runs.length === 0 && (
          <p className="text-sm text-muted-foreground">прогонов ещё не было</p>
        )}
        {runs.length > 0 && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Дата</th>
                <th className="py-2">Запуск</th>
                <th className="py-2">Категория</th>
                <th className="py-2">Статус</th>
                <th className="py-2">Итог / ошибка</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id} className="border-b align-top">
                  <td className="py-2">{r.run_date}</td>
                  <td className="py-2">
                    {r.trigger === "manual" ? "вручную" : "расписание"}
                  </td>
                  <td className="py-2">{r.topic ?? "—"}</td>
                  <td className="py-2">
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs ${
                        r.status === "success"
                          ? "bg-green-500/15 text-green-700 dark:text-green-400"
                          : r.status === "failed"
                            ? "bg-red-500/15 text-red-700 dark:text-red-400"
                            : "bg-muted text-muted-foreground"
                      }`}
                    >
                      {STATUS_RU[r.status] ?? r.status}
                    </span>
                  </td>
                  <td className="max-w-md py-2 text-xs text-muted-foreground">
                    {r.error ?? r.detail ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
