"use client";

// D-079 (owner, 19.12.2026): the AI publishing conveyor — n8n-style
// blocks over the existing Studio machinery. The owner only toggles the
// pipeline and edits the source registry; the daily run needs nobody.

import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

interface Settings {
  enabled: boolean;
  publish_from_local: string;
  publish_to_local: string;
  diversity_days: number;
  planned_at_utc?: string | null;
  // D-079a: per-block tuning
  topic_lookback_days: number;
  source_min_text_len: number;
  prompt_template?: string | null;
  media_enabled: boolean;
  media_max_photos: number;
  cta_text?: string | null;
  require_topic_match: boolean;
  follow_content_model: boolean;
}
interface Source {
  id: number;
  kind: string;
  handle: string;
  label?: string | null;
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
  log?: string | null;
  steps: RunStep[];
}

// D-079a: the conveyor blocks as large cards; each opens a pop-up with
// the block's instruction (what/how it works) and its owner-tunable
// settings (the tunables map onto PATCH /ai-pipeline/settings fields).
type BlockKey =
  | "topic"
  | "source"
  | "generate"
  | "media"
  | "publish"
  | "deliver";

const BLOCKS: {
  key: BlockKey;
  title: string;
  what: string;
  how: string[];
  fields: string[];
}[] = [
  {
    key: "topic",
    title: "1. Тема дня",
    what: "Выбирает категорию поста по Контентной модели (40/25/35): считает фактический микс доставленных публикаций и берёт самую недобранную.",
    how: [
      "Считает публикации со статусом «опубликовано» за окно (по умолчанию 30 дней).",
      "Для каждой категории считает разрыв: цель − факт. Берёт категорию с наибольшим разрывом.",
      "При равных разрывах категории ротируются между прогонами — для разнообразия.",
    ],
    fields: ["topic_lookback_days"],
  },
  {
    key: "source",
    title: "2. Сбор материала",
    what: "Проходит по включённым источникам реестра и берёт самый свежий подходящий пост выбранной категории — основу для AI, не для копирования.",
    how: [
      "Источники: Telegram (t.me/s), Instagram, RSS, YouTube, TikTok, Facebook — публичные страницы, best-effort; свои заготовки — этап 4.",
      "Текст должен быть не короче заданного минимума и — если включён фильтр — содержать ключевое слово категории (можно отключить: тогда берётся самый свежий материал).",
      "Материал не должен уже быть в базе и не должен использоваться в окне антиповтора.",
      "Медиа берутся только из источников с режимом «текст + медиа».",
    ],
    fields: ["source_min_text_len", "require_topic_match"],
  },
  {
    key: "generate",
    title: "3. AI-генерация",
    what: "Пишет оригинальный RU-пост через Z.ai по вашему промпту, затем переводит его на английский тем же адаптером. Приписка независимого дистрибьютора обязательна.",
    how: [
      "Промпт собирается из шаблона: подставляются категория, текст-основа и лимит знаков.",
      "Лимиты соблюдаются автоматически: под фото — 1024 (с припиской), текстовый пост — до ~3500.",
      "Комплаенс проверяют гейты на следующем шаге — промпт их не обходит.",
    ],
    fields: ["prompt_template"],
  },
  {
    key: "media",
    title: "4. Медиа",
    what: "Скачивает фото или видео из исходного поста одобренного источника и прикрепляет к материалу с подтверждёнными правами.",
    how: [
      "Только файлы с CDN Telegram (https), потоковая загрузка с лимитами.",
      "Фото: до 10 штук по 10 МБ; видео: одно до 50 МБ (MP4). Проверка magic-байтов.",
      "Если медиа скачать не удалось — пост уходит текстом, прогон не падает.",
      "Видео из постов, где файл не отдаётся напрямую, можно извлекать через cobalt-совместимый загрузчик: задайте MEDIA_EXTRACTOR_URL в .env (D-085).",
    ],
    fields: ["media_enabled", "media_max_photos"],
  },
  {
    key: "publish",
    title: "5. Публикации RU+EN",
    what: "Создает материал, EN-перевод и публикации для обоих каналов — ровно как в Студии, со всеми гейтами комплаенса.",
    how: [
      "Гейты проверяют приписку, обещания дохода и лимиты Telegram; заблокированный текст не уйдёт.",
      "При блоке одной из пары блокируются обе публикации — в канал не уходит половина.",
      "Опциональная CTA-строка проходит те же проверки.",
    ],
    fields: ["cta_text"],
  },
  {
    key: "deliver",
    title: "6. Доставка",
    what: "Доставляет одобренную пару в случайный момент внутри вашего диапазона; результат оценивается по фактическим статусам публикаций.",
    how: [
      "Случайный момент внутри диапазона делает посты естественнее (не «по будильнику»).",
      "Дополнительно действуют окна публикаций каналов — недоставленное ждёт своего окна у бота.",
      "Раз в сутки: повторный прогон в тот же день не создаёт второй пост.",
    ],
    fields: [],
  },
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
  // D-079a: the block whose instruction/settings pop-up is open
  const [openBlock, setOpenBlock] = useState<BlockKey | null>(null);
  // D-090: the run whose full report pop-up is open
  const [openReport, setOpenReport] = useState<Run | null>(null);
  // D-085: per-row hidden file inputs for the manual-source blanks
  const uploadInputs = useRef<Record<number, HTMLInputElement | null>>({});
  // new-source form
  const [form, setForm] = useState({
    kind: "telegram",
    handle: "",
    label: "",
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

  async function uploadBlank(sourceId: number, file: File) {
    setBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      await apiFetch(`/api/v1/ai-pipeline/sources/${sourceId}/media`, {
        method: "POST",
        body: form,
      });
      setMessage("Заготовка загружена — конвейер использует её один раз.");
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "ошибка загрузки");
    } finally {
      setBusy(false);
    }
  }

  async function clearJournal() {
    setBusy(true);
    try {
      await apiFetch("/api/v1/ai-pipeline/runs", { method: "DELETE" });
      setRuns([]);
      setMessage(null);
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
      if (run.status === "success") {
        setMessage(`Готово: пост опубликован (категория: ${run.topic ?? "—"}).`);
      } else {
        // D-091: the full report opens in a pop-up; the banner keeps a
        // short line + the red button to reopen it
        setMessage(
          `Прогон завершён со статусом «${STATUS_RU[run.status] ?? run.status}»: ${run.error ?? "—"}`,
        );
        setOpenReport(run);
      }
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
          <div className="flex items-center gap-3">
            {settings && (
              <label
                className="flex items-center gap-2 text-sm"
                title={
                  settings.follow_content_model
                    ? "Вкл.: каждый пост закрывает дефицитную категорию Контентной модели (40/25/35)."
                    : "Выкл.: конвейер берёт самый свежий материал без привязки к категориям."
                }
              >
                <input
                  type="checkbox"
                  className="h-4 w-4"
                  checked={settings.follow_content_model}
                  disabled={busy}
                  onChange={(e) =>
                    void patchSettings({
                      follow_content_model: e.target.checked,
                    })
                  }
                />
                Соблюдать контентную модель
              </label>
            )}
            <button
              className="rounded-full bg-primary px-4 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
              disabled={busy}
              onClick={() => void runNow()}
            >
              Выполнить сейчас
            </button>
          </div>
        )}
      </div>
      {message && (
        <div className="rounded border bg-muted/40 p-2 text-sm">
          {message}
          {lastRun && lastRun.status === "failed" && (
            <button
              className="ml-2 rounded bg-red-600 px-2 py-0.5 text-xs text-white hover:bg-red-700"
              onClick={() => setOpenReport(lastRun)}
            >
              Отчёт
            </button>
          )}
        </div>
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

      {/* Блоки конвейера — крупные карточки (D-079a) */}
      <section className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Конвейер (последний прогон)</h2>
          {lastRun && (
            <div className="text-xs text-muted-foreground">
              Прогон #{lastRun.id}: {lastRun.run_date} (
              {lastRun.trigger === "manual" ? "вручную" : "по расписанию"}),{" "}
              {STATUS_RU[lastRun.status] ?? lastRun.status}
              {lastRun.topic ? `, категория: ${lastRun.topic}` : ""}
              {lastRun.error ? ` — ${lastRun.error}` : ""}
            </div>
          )}
        </div>
        <div className="grid gap-3 lg:grid-cols-3 md:grid-cols-2">
          {BLOCKS.map((block) => {
            const st = stepStatus(block.key);
            const color =
              st === "ok"
                ? "bg-green-500/15 text-green-700 dark:text-green-400"
                : st === "error"
                  ? "bg-red-500/15 text-red-700 dark:text-red-400"
                  : st === "skipped"
                    ? "bg-amber-500/15 text-amber-700 dark:text-amber-400"
                    : "bg-muted text-muted-foreground";
            const stepDetail = lastRun?.steps.find(
              (x) => x.step === block.key,
            )?.detail;
            return (
              <div
                key={block.key}
                className="flex min-h-[190px] flex-col justify-between rounded-lg border bg-card p-4 shadow-sm"
              >
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="font-semibold">{block.title}</h3>
                    <span className={`rounded-full px-2 py-0.5 text-xs ${color}`}>
                      {st ? (STATUS_RU[st] ?? st) : "нет данных"}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground">{block.what}</p>
                  {stepDetail && (
                    <p
                      className="line-clamp-2 text-xs"
                      title={stepDetail}
                    >
                      {stepDetail}
                    </p>
                  )}
                </div>
                {canManage && (
                  <button
                    className="mt-3 w-fit rounded-full border px-3 py-1 text-xs hover:bg-accent"
                    onClick={() => setOpenBlock(block.key)}
                  >
                    Как работает и настраивается…
                  </button>
                )}
              </div>
            );
          })}
        </div>
      </section>

      {/* Поп-ап блока: инструкция + настройки (D-079a) */}
      {openBlock && settings && (
        <div
          className="fixed inset-0 z-40 flex items-center justify-center bg-black/50 p-4"
          onClick={() => setOpenBlock(null)}
        >
          <div
            className="max-h-[85vh] w-full max-w-2xl overflow-auto rounded-lg bg-card p-4 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            {(() => {
              const block = BLOCKS.find((b) => b.key === openBlock)!;
              const st = stepStatus(block.key);
              const stepDetail = lastRun?.steps.find(
                (x) => x.step === block.key,
              )?.detail;
              return (
                <>
                  <div className="mb-2 flex items-center justify-between">
                    <h3 className="font-semibold">{block.title}</h3>
                    <button
                      className="rounded px-1 hover:bg-accent"
                      onClick={() => setOpenBlock(null)}
                    >
                      ✕
                    </button>
                  </div>
                  <div className="mb-3 flex items-center gap-2 text-xs text-muted-foreground">
                    <span
                      className={`rounded-full px-2 py-0.5 ${
                        st === "ok"
                          ? "bg-green-500/15 text-green-700 dark:text-green-400"
                          : st === "error"
                            ? "bg-red-500/15 text-red-700 dark:text-red-400"
                            : st === "skipped"
                              ? "bg-amber-500/15 text-amber-700 dark:text-amber-400"
                              : "bg-muted"
                      }`}
                    >
                      последний прогон: {st ? (STATUS_RU[st] ?? st) : "нет данных"}
                    </span>
                    {stepDetail && <span className="truncate">{stepDetail}</span>}
                  </div>
                  <p className="mb-2 text-sm">{block.what}</p>
                  <div className="mb-4 rounded border bg-muted/40 p-3 text-sm">
                    <div className="mb-1 font-medium">Как это работает</div>
                    <ol className="list-decimal space-y-1 pl-5 text-xs text-muted-foreground">
                      {block.how.map((line) => (
                        <li key={line}>{line}</li>
                      ))}
                    </ol>
                  </div>
                  {canManage && block.fields.length > 0 && (
                    <div className="space-y-3 border-t pt-3">
                      <div className="text-sm font-medium">
                        Настройки блока
                      </div>
                      {block.fields.includes("topic_lookback_days") && (
                        <label className="flex items-center gap-2 text-sm">
                          Окно контент-микса, дней:
                          <input
                            type="number"
                            min={1}
                            max={365}
                            className="w-24 rounded border px-2 py-1"
                            value={settings.topic_lookback_days}
                            onChange={(e) => {
                              const v = Number(e.target.value);
                              if (v >= 1 && v <= 365)
                                setSettings({ ...settings, topic_lookback_days: v });
                            }}
                          />
                        </label>
                      )}
                      {block.fields.includes("source_min_text_len") && (
                        <label className="flex items-center gap-2 text-sm">
                          Минимальная длина текста из источника:
                          <input
                            type="number"
                            min={20}
                            max={2000}
                            className="w-24 rounded border px-2 py-1"
                            value={settings.source_min_text_len}
                            onChange={(e) => {
                              const v = Number(e.target.value);
                              if (v >= 20 && v <= 2000)
                                setSettings({ ...settings, source_min_text_len: v });
                            }}
                          />
                        </label>
                      )}
                      {block.fields.includes("require_topic_match") && (
                        <label className="flex items-center gap-2 text-sm">
                          <input
                            type="checkbox"
                            checked={settings.require_topic_match}
                            onChange={(e) =>
                              setSettings({
                                ...settings,
                                require_topic_match: e.target.checked,
                              })
                            }
                          />
                          Требовать совпадение с категорией (выкл. — брать самый свежий материал)
                        </label>
                      )}
                      {block.fields.includes("prompt_template") && (
                        <label className="flex flex-col gap-1 text-sm">
                          <span>
                            Шаблон промпта (подставляются {"{category_label}"},{" "}
                            {"{source_text}"}, {"{limit}"}). Пусто — встроенный
                            промпт.
                          </span>
                          <textarea
                            className="min-h-32 rounded border p-2 font-mono text-xs"
                            value={settings.prompt_template ?? ""}
                            onChange={(e) =>
                              setSettings({
                                ...settings,
                                prompt_template: e.target.value,
                              })
                            }
                          />
                        </label>
                      )}
                      {block.fields.includes("media_enabled") && (
                        <label className="flex items-center gap-2 text-sm">
                          <input
                            type="checkbox"
                            checked={settings.media_enabled}
                            onChange={(e) =>
                              setSettings({
                                ...settings,
                                media_enabled: e.target.checked,
                              })
                            }
                          />
                          Прикреплять медиа из источника
                        </label>
                      )}
                      {block.fields.includes("media_max_photos") && (
                        <label className="flex items-center gap-2 text-sm">
                          Максимум фото в посте:
                          <select
                            className="rounded border px-2 py-1"
                            value={settings.media_max_photos}
                            onChange={(e) =>
                              setSettings({
                                ...settings,
                                media_max_photos: Number(e.target.value),
                              })
                            }
                          >
                            {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => (
                              <option key={n} value={n}>
                                {n}
                              </option>
                            ))}
                          </select>
                        </label>
                      )}
                      {block.fields.includes("cta_text") && (
                        <label className="flex flex-col gap-1 text-sm">
                          <span>
                            CTA-строка в конце поста (необязательно; проходит
                            те же гейты)
                          </span>
                          <input
                            className="rounded border px-2 py-1"
                            value={settings.cta_text ?? ""}
                            onChange={(e) =>
                              setSettings({ ...settings, cta_text: e.target.value })
                            }
                          />
                        </label>
                      )}
                      <button
                        className="rounded-full bg-primary px-4 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                        disabled={busy}
                        onClick={() => {
                          const payload: Partial<Settings> = {};
                          for (const f of block.fields) {
                            (payload as Record<string, unknown>)[f] =
                              settings[f as keyof Settings];
                          }
                          void patchSettings(payload);
                          setOpenBlock(null);
                        }}
                      >
                        Сохранить настройки блока
                      </button>
                    </div>
                  )}
                  {canManage && block.fields.length === 0 && (
                    <div className="border-t pt-3 text-xs text-muted-foreground">
                      У блока нет отдельных настроек — расписание и
                      антиповтор задаются вверху страницы.
                    </div>
                  )}
                </>
              );
            })()}
          </div>
        </div>
      )}

      {/* Источники */}
      <section className="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
        <h2 className="font-semibold">Источники (одобренные вами)</h2>
        <p className="text-xs text-muted-foreground">
          Конвейер использует только включённые источники из этого реестра.
          Медиа из одобренного источника получает подтверждение прав
          автоматически (D-079). Язык материала определяется автоматически:
          пост публикуется на русском и в английском переводе — в оба
          канала (D-081).
        </p>
        {sources.length > 0 && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Тип</th>
                <th className="py-2">Канал / профиль</th>
                <th className="py-2">Название</th>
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
                      {s.kind === "manual" && (
                        <>
                          <input
                            ref={(el) => {
                              uploadInputs.current[s.id] = el;
                            }}
                            type="file"
                            accept="image/jpeg,image/png,image/webp,video/mp4"
                            className="hidden"
                            onChange={(e) => {
                              const f = e.target.files?.[0];
                              e.target.value = "";
                              if (f) void uploadBlank(s.id, f);
                            }}
                          />
                          <button
                            className="mr-1 rounded bg-primary/15 px-2 py-0.5 text-xs text-primary hover:bg-primary/25"
                            disabled={busy}
                            title="Загрузить фото (≤10 МБ) или видео MP4 (≤50 МБ) — конвейер использует каждую заготовку один раз"
                            onClick={() => uploadInputs.current[s.id]?.click()}
                          >
                            Загрузить
                          </button>
                        </>
                      )}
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
              <option value="facebook">Facebook</option>
              <option value="tiktok">TikTok</option>
              <option value="youtube">YouTube</option>
              <option value="manual">Свои заготовки</option>
            </select>
            <input
              className="w-48 rounded border px-2 py-1"
              placeholder="@канал или ссылка (t.me/…, instagram.com/…, RSS)"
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
        <div className="flex items-center justify-between">
          <h2 className="font-semibold">Журнал прогонов</h2>
          {canManage && runs.length > 0 && (
            <button
              className="rounded-full bg-destructive/15 px-3 py-1 text-xs text-destructive hover:bg-destructive/25 disabled:opacity-50"
              disabled={busy}
              onClick={() => void clearJournal()}
            >
              Очистить журнал
            </button>
          )}
        </div>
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
                    {r.status === "failed" && (
                      <button
                        className="ml-2 rounded bg-red-600 px-2 py-0.5 text-xs text-white hover:bg-red-700"
                        disabled={busy}
                        onClick={() => setOpenReport(r)}
                      >
                        Отчёт
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {/* Поп-ап отчёта прогона (D-090) */}
      {openReport && (
        <div
          className="fixed inset-0 z-40 flex items-center justify-center bg-black/50 p-4"
          onClick={() => setOpenReport(null)}
        >
          <div
            className="max-h-[85vh] w-full max-w-3xl overflow-auto rounded-lg bg-card p-4 shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="mb-2 flex items-center justify-between">
              <h3 className="font-semibold">
                Отчёт: прогон #{openReport.id} от {openReport.run_date} (
                {openReport.trigger === "manual" ? "вручную" : "по расписанию"})
              </h3>
              <button
                className="rounded px-1 hover:bg-accent"
                onClick={() => setOpenReport(null)}
              >
                ✕
              </button>
            </div>
            <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
              <span
                className={`rounded-full px-2 py-0.5 ${
                  openReport.status === "success"
                    ? "bg-green-500/15 text-green-700 dark:text-green-400"
                    : openReport.status === "failed"
                      ? "bg-red-500/15 text-red-700 dark:text-red-400"
                      : "bg-muted text-muted-foreground"
                }`}
              >
                {STATUS_RU[openReport.status] ?? openReport.status}
              </span>
              {openReport.topic && <span>категория: {openReport.topic}</span>}
              {openReport.detail && <span>доставка: {openReport.detail}</span>}
            </div>
            {openReport.error && (
              <div className="mb-3 rounded border border-red-300 bg-red-500/10 p-2 text-sm text-red-700 dark:text-red-400">
                {openReport.error}
              </div>
            )}
            <div className="mb-3 space-y-2 text-sm">
              <div className="font-medium">Шаги конвейера</div>
              {openReport.steps.map((st) => (
                <div key={st.step} className="flex gap-2 text-xs">
                  <span
                    className={`w-fit rounded px-1.5 py-0.5 ${
                      st.status === "ok"
                        ? "bg-green-500/15 text-green-700 dark:text-green-400"
                        : st.status === "error"
                          ? "bg-red-500/15 text-red-700 dark:text-red-400"
                          : st.status === "skipped"
                            ? "bg-amber-500/15 text-amber-700 dark:text-amber-400"
                            : "bg-muted text-muted-foreground"
                    }`}
                  >
                    {STATUS_RU[st.status] ?? st.status}
                  </span>
                  <span className="font-medium">
                    {BLOCKS.find((b) => b.key === st.step)?.title ?? st.step}
                  </span>
                  {st.detail && (
                    <span className="text-muted-foreground">{st.detail}</span>
                  )}
                </div>
              ))}
            </div>
            {openReport.log && (
              <div className="border-t pt-2">
                <div className="mb-1 text-sm font-medium">Полный лог</div>
                <pre className="whitespace-pre-wrap rounded bg-muted/40 p-2 font-mono text-xs">
                  {openReport.log}
                </pre>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
