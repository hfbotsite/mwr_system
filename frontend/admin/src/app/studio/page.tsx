/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount (auth-gated admin page) */
"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { apiFetch, hasPermission, usePermission } from "@/lib/api";

interface Item {
  id: number;
  title: string;
  status: string;
}
interface Translation {
  id: number;
  content_item_id: number;
  language: string;
  title: string;
  body_text: string;
  status: string;
  tokens_used?: number | null;
}
interface Channel {
  id: number;
  code: string;
  kind: string;
  chat_id: string;
  language: string | null;
  is_active: boolean;
}
interface Source {
  id: number;
  code: string;
  name: string;
  url: string | null;
}
interface Publication {
  id: number;
  content_item_id: number;
  channel_id: number;
  mode: string;
  status: string;
  blocked_reason: string | null;
}

const STATUS_RU: Record<string, string> = {
  discovered: "найден",
  draft: "черновик (на проверке)",
  ready: "готов к публикации",
  approved: "одобрено",
  pending: "ожидает решения",
  published: "опубликовано",
  failed: "ошибка доставки",
  blocked: "заблокировано",
  rejected: "отклонено",
};

export default function StudioPage() {
  const [items, setItems] = useState<Item[]>([]);
  const [itemId, setItemId] = useState<number | null>(null);
  const [translations, setTranslations] = useState<Translation[]>([]);
  const [language, setLanguage] = useState<"ru" | "en">("en");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const canManage = hasPermission("content:manage");
  const canPublish = usePermission("content:publish");

  // Раздел 1: источники новостей и сканирование
  const [sources, setSources] = useState<Source[]>([]);
  const [srcCode, setSrcCode] = useState("");
  const [srcName, setSrcName] = useState("");
  const [srcUrl, setSrcUrl] = useState("");
  const [scanning, setScanning] = useState(false);
  const [scanResult, setScanResult] = useState<string | null>(null);

  // Раздел 2: создание поста с фото
  const [channels, setChannels] = useState<Channel[]>([]);
  const [postTitle, setPostTitle] = useState("");
  const [postBody, setPostBody] = useState("");
  const [postLanguage, setPostLanguage] = useState<"ru" | "en">("ru");
  const [postChannel, setPostChannel] = useState<number | "">("");
  const [postMode, setPostMode] = useState<"auto" | "conditional" | "manual_review">("manual_review");
  const [photos, setPhotos] = useState<File[]>([]);
  const [posting, setPosting] = useState(false);
  const [withAiTranslate, setWithAiTranslate] = useState(false);
  const [aiGenEnabled, setAiGenEnabled] = useState(false);
  const [genPrompt, setGenPrompt] = useState("");
  const [genLang, setGenLang] = useState<"ru" | "en">("ru");
  const [genBusy, setGenBusy] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Раздел 3: одобрение публикаций
  const [publications, setPublications] = useState<Publication[] | null>(null);
  const [rowChannel, setRowChannel] = useState<Record<number, "ru" | "en" | "both">>({});

  const [aiBusy, setAiBusy] = useState(false);
  // Auto-translate on approval: UI preference, persisted per browser.
  const autoTranslate = useSyncExternalStore(
    (cb) => {
      window.addEventListener("tgi_auto_translate", cb);
      return () => window.removeEventListener("tgi_auto_translate", cb);
    },
    () => localStorage.getItem("tgi_auto_translate") !== "off",
    () => true, // server snapshot: auto-translate on (matches SSR HTML)
  );
  function setAutoTranslatePref(value: boolean) {
    localStorage.setItem("tgi_auto_translate", value ? "on" : "off");
    window.dispatchEvent(new Event("tgi_auto_translate"));
  }
  const [preview, setPreview] = useState<{
    title: string;
    body: string;
    photos: string[];
    pubId: number;
    pubStatus: string;
    trs: Translation[];
    ruTitle: string | null;
    ruBody: string | null;
  } | null>(null);

  // Telegram-post preview: item text + media blobs (Bearer-safe images).
  async function openPreview(
    itemIdP: number,
    fallbackTitle: string,
    pubId: number,
    pubStatus: string,
    lang: "ru" | "en" = "ru",
  ) {
    setPreview({
      title: fallbackTitle,
      body: "Загрузка…",
      photos: [],
      pubId,
      pubStatus,
      trs: [],
      ruTitle: null,
      ruBody: null,
    });
    try {
      const item = await apiFetch<{ title: string; body_text: string }>(
        `/api/v1/content/items/${itemIdP}`,
      );
      const trs = await apiFetch<Translation[]>(
        `/api/v1/content/items/${itemIdP}/translations`,
      );
      const assets = await apiFetch<{ id: number; content_item_id: number | null }[]>(
        "/api/v1/media/assets",
      );
      const mine = assets.filter((a) => a.content_item_id === itemIdP);
      const photos: string[] = [];
      for (const a of mine) {
        const r = await fetch(`/api/v1/content/media/${a.id}/file`, {
          headers: {
            Authorization: `Bearer ${localStorage.getItem("tgi_admin_token") ?? ""}`,
          },
        });
        if (r.ok) photos.push(URL.createObjectURL(await r.blob()));
      }
      // When previewing the EN publication, the EN translation is the post.
      const enTr = trs.find((t) => t.language === "en");
      const main =
        lang === "en" && enTr
          ? { title: enTr.title, body: enTr.body_text }
          : { title: item.title, body: item.body_text };
      setPreview({
        title: main.title,
        body: main.body,
        photos,
        pubId,
        pubStatus,
        trs,
        ruTitle: lang === "en" ? item.title : null,
        ruBody: lang === "en" ? item.body_text : null,
      });
    } catch (e) {
      setPreview({
        title: fallbackTitle,
        body: e instanceof Error ? e.message : "ошибка",
        photos: [],
        pubId,
        pubStatus,
        trs: [],
        ruTitle: null,
        ruBody: null,
      });
    }
  }

  // Autolink plain URLs so the preview matches Telegram rendering.
  function renderBody(text: string) {
    return text.split(/(https?:\/\/\S+)/g).map((part, i) =>
      /^https?:\/\/\S+$/.test(part) ? (
        <a key={i} href={part} target="_blank" rel="noreferrer" className="text-primary underline">
          {part}
        </a>
      ) : (
        part
      ),
    );
  }
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try {
      const list = await apiFetch<{ items: Item[] }>("/api/v1/content/items");
      setItems(list.items);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }, []);

  // All translations (for the EN title column in section 3).
  const [allTranslations, setAllTranslations] = useState<Translation[]>([]);

  const loadPublications = useCallback(async () => {
    try {
      const d = await apiFetch<{ items: Publication[] }>("/api/v1/content/publications");
      setPublications(d.items);
      setAllTranslations(
        (await apiFetch<{ items: Translation[] }>("/api/v1/content/translations")).items,
      );
      setError(null);
    } catch {
      setPublications(null);
    }
  }, []);

  useEffect(() => {
    void load();
    if (!canManage) return;
    apiFetch<Source[]>("/api/v1/content/sources").then(setSources).catch(() => setSources([]));
    apiFetch<Channel[]>("/api/v1/content/channels")
      .then((rows) => setChannels(rows.filter((c) => c.is_active && c.kind === "telegram")))
      .catch(() => setChannels([]));
    void loadPublications();
  }, [canManage, load, loadPublications]);

  // Deep link: /studio?preview=<itemId>&lang=ru|en opens the preview modal
  const [deepLink, setDeepLink] = useState<string | null>(null);
  useEffect(() => {
    setDeepLink(window.location.search);
  }, []);
  const previewParam = new URLSearchParams(deepLink ?? "").get("preview") ?? null;
  const previewLang = new URLSearchParams(deepLink ?? "").get("lang") === "en" ? "en" : "ru";
  useEffect(() => {
    if (items.length === 0 || !previewParam) return;
    const id = Number(previewParam);
    const item = items.find((i) => i.id === id);
    if (!item) return;
    void openPreview(id, item.title, 0, "no-publication", previewLang);
  }, [items, previewParam, previewLang, openPreview]);

  const loadTranslations = useCallback(async (uid: number) => {
    setTranslations(await apiFetch<Translation[]>(`/api/v1/content/items/${uid}/translations`));
  }, []);

  async function addSource() {
    setScanning(true);
    try {
      await apiFetch("/api/v1/content/sources", {
        method: "POST",
        body: JSON.stringify({ code: srcCode, name: srcName, url: srcUrl, kind: "rss" }),
      });
      setMessage(`Источник ${srcCode} добавлен`);
      setSrcCode("");
      setSrcName("");
      setSrcUrl("");
      setSources(await apiFetch<Source[]>("/api/v1/content/sources"));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setScanning(false);
    }
  }

  async function scanNews() {
    setScanning(true);
    try {
      const res = await apiFetch<{ created: number; skipped: number }>(
        "/api/v1/content/pipeline/ingest",
        { method: "POST", body: "{}" },
      );
      setScanResult(`Сканирование завершено: новых материалов ${res.created}, пропущено дублей ${res.skipped}`);
      setError(null);
      await load();
    } catch (e) {
      setScanResult(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setScanning(false);
    }
  }

  async function generateText() {
    setGenBusy(true);
    try {
      const res = await apiFetch<{ text: string }>("/api/v1/content/generate", {
        method: "POST",
        body: JSON.stringify({ prompt: genPrompt, language: genLang }),
      });
      setPostBody(res.text);
      if (genLang !== postLanguage) setPostLanguage(genLang);
      setMessage("Текст сгенерирован — отредактируйте при необходимости");
      setError(null);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setGenBusy(false);
    }
  }

  async function createPhotoPost() {
    if (!postChannel) {
      setError("Выберите канал публикации");
      return;
    }
    if (photos.length > 10) {
      setError("Максимум 10 фото на пост (лимит Telegram media group)");
      return;
    }
    for (const f of photos) {
      if (f.size > 10 * 1024 * 1024) {
        setError(`Фото ${f.name} больше 10 МБ — сервер отклонит файл`);
        return;
      }
      if (!["image/jpeg", "image/png", "image/webp"].includes(f.type)) {
        setError(`${f.name}: поддерживаются только JPEG/PNG/WebP`);
        return;
      }
    }
    setPosting(true);
    try {
      const created = await apiFetch<Item>("/api/v1/content/items", {
        method: "POST",
        body: JSON.stringify({ title: postTitle, body_text: postBody, language: postLanguage }),
      });
      for (const f of photos) {
        const form = new FormData();
        form.append("file", f);
        await apiFetch(`/api/v1/content/items/${created.id}/media/upload`, {
          method: "POST",
          body: form,
        });
      }
      const publication = await apiFetch<Publication>("/api/v1/content/publications", {
        method: "POST",
        body: JSON.stringify({
          content_item_id: created.id,
          channel_id: Number(postChannel),
          mode: postMode,
        }),
      });
      let extra = "";
      if (withAiTranslate) {
        const tgt = postLanguage === "ru" ? "en" : "ru";
        await apiFetch(`/api/v1/content/items/${created.id}/translations/ai-draft`, {
          method: "POST",
          body: JSON.stringify({ target_language: tgt }),
        });
        extra = `; AI-черновик ${tgt.toUpperCase()} создан — проверьте в разделе 2 (Материал #${created.id})`;
      }
      const where = publication.status === "approved"
        ? "одобрена — доставит бот"
        : publication.status === "pending"
          ? "ожидает решения (раздел 3)"
          : `заблокирована гейтами${publication.blocked_reason ? `: ${publication.blocked_reason}` : ""}`;
      setMessage(`Пост #${created.id} создан, публикация ${where}${extra}`);
      setError(null);
      setPostTitle("");
      setPostBody("");
      setPhotos([]);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await load();
      await loadPublications();  // раздел 3 обновляется сразу, без перезагрузки страницы
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setPosting(false);
    }
  }

  async function aiDraft() {
    if (itemId === null) return;
    setAiBusy(true);
    try {
      const draft = await apiFetch<Translation>(
        `/api/v1/content/items/${itemId}/translations/ai-draft`,
        { method: "POST", body: JSON.stringify({ target_language: language }) },
      );
      setTitle(draft.title);
      setBody(draft.body_text);
      setMessage("AI-черновик создан (draft) — проверьте факты и сохраните");
      setError(null);
      await loadTranslations(itemId);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setAiBusy(false);
    }
  }

  async function saveTranslation() {
    if (itemId === null) return;
    setSaving(true);
    try {
      await apiFetch(`/api/v1/content/items/${itemId}/translations`, {
        method: "POST",
        body: JSON.stringify({ language, title, body_text: body }),
      });
      setMessage("Перевод сохранён");
      setError(null);
      await loadTranslations(itemId);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setSaving(false);
    }
  }

  async function publishItem(
    itemId: number,
    choice: "ru" | "en" | "both",
    enTranslationId: number | null,
  ) {
    const langs = choice === "both" ? ["ru", "en"] : [choice];
    try {
      for (const lang of langs) {
        if (lang === "en" && enTranslationId === null) {
          setError(
            "Для EN-канала нужен EN-перевод материала — создайте AI-перевод в разделе 2",
          );
          return;
        }
        const ch = channels.find((x) => x.language === lang);
        if (!ch) {
          setError(
            `Активный ${lang.toUpperCase()}-канал не найден — добавьте его в разделе 1`,
          );
          return;
        }
        await apiFetch("/api/v1/content/publications", {
          method: "POST",
          body: JSON.stringify({
            content_item_id: itemId,
            channel_id: ch.id,
            mode: "manual_review",
            translation_id: lang === "en" ? enTranslationId : null,
          }),
        });
      }
      setMessage("Публикации созданы — одобрите их в таблице выше");
      setError(null);
      await loadPublications();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  async function act(id: number, action: "approve" | "reject" | "retry" | "deliver") {
    try {
      await apiFetch(
        `/api/v1/content/publications/${id}/${action}${
          action === "approve" ? `?auto_translate=${autoTranslate}` : ""
        }`,
        { method: "POST" },
      );
      setMessage("Действие выполнено");
      setError(null);
      const d = await apiFetch<{ items: Publication[] }>("/api/v1/content/publications");
      setPublications(d.items);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold">Студия контента</h1>
        <p className="text-sm text-muted-foreground">
          Полный цикл работы с контентом: сканирование новостей → создание и
          перевод → одобрение и публикация.
        </p>
      </div>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-green-600">{message}</div>}

      {/* Раздел 1 */}
      <section className="space-y-2 rounded-lg border bg-card p-4 shadow-sm">
        <h2 className="font-semibold">
          1. Сканировать новости
          <span className="ml-2 cursor-help text-xs text-muted-foreground" title="Добавьте ссылку на сайт или RSS/Telegram-канал источника и нажмите «Сканировать». Найденные материалы появятся в списке ниже со статусом «найден» и станут доступны в разделе 2.">
            ⓘ
          </span>
        </h2>
        <p className="text-xs text-muted-foreground">
          Источники: официальные сайты MWR Life / Travel Advantage, RSS-ленты
          и Telegram-каналы. Сканирование парсит новости и анонсы и создаёт
          материалы здесь.
        </p>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <input className="w-32 rounded border px-2 py-1" placeholder="Код (напр. mwr-news)" value={srcCode} onChange={(e) => setSrcCode(e.target.value)} />
          <input className="w-56 rounded border px-2 py-1" placeholder="Название источника" value={srcName} onChange={(e) => setSrcName(e.target.value)} />
          <input className="w-72 rounded border px-2 py-1" placeholder="URL (сайт / rss / канал)" value={srcUrl} onChange={(e) => setSrcUrl(e.target.value)} />
          <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90 disabled:opacity-50" disabled={scanning || !srcCode || !srcUrl} onClick={() => void addSource()}>
            Добавить источник
          </button>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90 disabled:opacity-50" disabled={scanning} onClick={() => void scanNews()}>
            {scanning ? "Сканируем…" : "Сканировать новости"}
          </button>
          <span className="text-xs text-muted-foreground">Запускает парсинг всех активных источников.</span>
        </div>
        {scanResult && <div className="text-sm text-green-600">{scanResult}</div>}
        {sources.length > 0 && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Код</th>
                <th className="py-2">Название</th>
                <th className="py-2">URL</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((s) => (
                <tr key={s.id} className="border-b">
                  <td className="py-2 font-medium">{s.code}</td>
                  <td className="py-2">{s.name}</td>
                  <td className="py-2 text-muted-foreground">{s.url}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {/* Раздел 2 */}
      <section className="space-y-3 rounded-lg border bg-card p-4 shadow-sm">
        <h2 className="font-semibold">2. Создание контента и перевод</h2>
        <h3 className="text-sm font-medium">Новый пост с фото</h3>
        <input className="w-full rounded border px-2 py-1 text-sm" placeholder="Заголовок поста" value={postTitle} onChange={(e) => setPostTitle(e.target.value)} />
        <label className="flex items-center gap-2 text-sm" title="Модель GLM напишет текст поста по вашему сценарию. Правила встроены: приписка независимого дистрибьютора MWR Life, без обещаний дохода. Сгенерированный текст попадёт в поле ниже — отредактируйте его перед публикацией.">
          <input type="checkbox" checked={aiGenEnabled} onChange={(e) => setAiGenEnabled(e.target.checked)} />
          Использовать AI генерацию
        </label>
        {aiGenEnabled && (
          <div className="space-y-2 rounded border p-3">
            <input className="w-full rounded border px-2 py-1 text-sm" placeholder="Промпт: о чём пост (напр. «лето в Турции — выгодные направления и советы»)" value={genPrompt} onChange={(e) => setGenPrompt(e.target.value)} />
            <div className="flex items-center gap-2 text-sm">
              <span>Язык текста:</span>
              <select className="rounded border px-2 py-1" value={genLang} onChange={(e) => setGenLang(e.target.value as "ru" | "en")}>
                <option value="ru">ru</option>
                <option value="en">en</option>
              </select>
              <button type="button" className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90 disabled:opacity-50" disabled={genBusy || genPrompt.length < 3} onClick={() => void generateText()}>
                {genBusy ? "…" : "Сгенерировать текст"}
              </button>
            </div>
            <p className="text-xs text-muted-foreground">
              Сгенерированный текст попадёт в поле «Текст поста» ниже — вы
              сможете отредактировать его перед публикацией. Приписка
              независимого дистрибьютора добавляется автоматически
              (требование compliance).
            </p>
          </div>
        )}
        <textarea className="min-h-32 w-full rounded border px-2 py-1 text-sm" placeholder="Текст поста. Требуется приписка «независимый дистрибьютор MWR Life» — без неё гейт auto/conditional заблокирует публикацию." value={postBody} onChange={(e) => setPostBody(e.target.value)} />
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <select className="rounded border px-2 py-1" value={postLanguage} onChange={(e) => setPostLanguage(e.target.value as "ru" | "en")}>
            <option value="ru">ru</option>
            <option value="en">en</option>
          </select>
          <select className="rounded border px-2 py-1" value={postChannel} onChange={(e) => setPostChannel(e.target.value ? Number(e.target.value) : "")}>
            <option value="">— канал —</option>
            {channels.map((c) => (
              <option key={c.id} value={c.id}>{c.code} ({c.chat_id})</option>
            ))}
          </select>
          <select className="rounded border px-2 py-1" value={postMode} onChange={(e) => setPostMode(e.target.value as "auto" | "conditional" | "manual_review")}>
            <option value="manual_review">manual review</option>
            <option value="conditional">conditional</option>
            <option value="auto">auto</option>
          </select>
          <input ref={fileInputRef} className="hidden" type="file" multiple accept="image/jpeg,image/png,image/webp" onChange={(e) => setPhotos(Array.from(e.target.files ?? []))} />
          <button type="button" className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => fileInputRef.current?.click()}>
            Выбрать фото
          </button>
          <span className="text-xs text-muted-foreground">
            {photos.length > 0 ? `выбрано файлов: ${photos.length} (до 10)` : "до 10 фото"}
          </span>
        </div>
        <label className="flex items-center gap-2 text-sm" title="После создания поста модель GLM подготовит черновик перевода на второй язык пары (ru↔en). Черновик появится в списке переводов ниже и на странице AI-переводы для проверки фактов (ТЗ §7.2-12).">
          <input type="checkbox" checked={withAiTranslate} onChange={(e) => setWithAiTranslate(e.target.checked)} />
          Создать также AI-перевод на второй язык (черновик)
        </label>
        <button className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50" disabled={posting || !postTitle || !postBody} onClick={() => void createPhotoPost()}>
          {posting ? "Создаём…" : "Создать пост и отправить на публикацию"}
        </button>

        <h3 className="pt-2 text-sm font-medium">Перевод выбранного материала</h3>
        <div className="flex items-center gap-2 text-sm">
          <span>Материал:</span>
          <select className="w-80 rounded border px-2 py-1" value={itemId ?? ""} onChange={(e) => {
            const uid = Number(e.target.value);
            setItemId(uid || null);
            if (uid) void loadTranslations(uid);
          }}>
            <option value="">— выберите —</option>
            {items.map((i) => (
              <option key={i.id} value={i.id}>#{i.id} [{i.status}] {i.title}</option>
            ))}
          </select>
          <select className="rounded border px-2 py-1" value={language} onChange={(e) => setLanguage(e.target.value as "ru" | "en")}>
            <option value="ru">ru</option>
            <option value="en">en</option>
          </select>
        </div>
        {itemId !== null && canManage && (
          <div className="space-y-2 rounded border p-3">
            <input className="w-full rounded border px-2 py-1 text-sm" placeholder="Заголовок перевода" value={title} onChange={(e) => setTitle(e.target.value)} />
            <textarea className="min-h-32 w-full rounded border px-2 py-1 text-sm" placeholder="Текст перевода. Требуется приписка «независимый дистрибьютор MWR Life» — без неё гейт auto/conditional заблокирует публикацию." value={body} onChange={(e) => setBody(e.target.value)} />
            <div className="flex flex-wrap items-center gap-2">
              <button className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50" disabled={aiBusy} onClick={() => void aiDraft()}>
                {aiBusy ? "…" : "AI-перевод"}
              </button>
              <button className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50" disabled={saving} onClick={() => void saveTranslation()}>
                {saving ? "…" : "Сохранить перевод"}
              </button>
              <span className="text-xs text-muted-foreground" title="Перевод не должен изменять фактические условия: числа, даты, цены переносятся 1:1 (проверяется автоматически).">
                Перевод не должен изменять фактические условия (ТЗ §7.2-12).
              </span>
            </div>
          </div>
        )}
        {itemId !== null && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Язык</th>
                <th className="py-2">Заголовок</th>
                <th className="py-2">Статус</th>
                <th className="py-2" title="Токены LLM, потраченные на AI-перевод (для ручных переводов — пусто)">Токены</th>
              </tr>
            </thead>
            <tbody>
              {translations.map((tr) => (
                <tr key={tr.id} className="border-b">
                  <td className="py-2 uppercase">{tr.language}</td>
                  <td className="py-2">{tr.title}</td>
                  <td className="py-2">{STATUS_RU[tr.status] ?? tr.status}</td>
                  <td className="py-2 text-muted-foreground">{tr.tokens_used ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {/* Раздел 3 */}
      <section className="space-y-2 rounded-lg border bg-card p-4 shadow-sm">
        <h2 className="font-semibold">
          3. Одобрение публикаций
          <label
            className="ml-4 inline-flex items-center gap-2 text-sm font-normal"
            title="Вкл: при одобрении RU-публикации автоматически создаётся EN-черновик AI-перевода (если его ещё нет). Выкл: публикация уходит только на русском."
          >
            <input
              type="checkbox"
              checked={autoTranslate}
              onChange={(e) => setAutoTranslatePref(e.target.checked)}
            />
            Авто-перевод EN при одобрении
          </label>
        </h2>
        <p className="text-xs text-muted-foreground" title="Одобрение отправляет публикацию боту для доставки в канал. Для материала автоматически создаётся EN-черновик AI-перевода, если его ещё нет (несколько секунд).">
          Одобрение отправляет публикацию боту для доставки в канал. Для
          материала автоматически создаётся EN-черновик AI-перевода, если его
          ещё нет (несколько секунд).
        </p>
        {items && items.length > 0 && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="p-3">Материал</th>
                <th className="p-3">Заголовок RU</th>
                <th className="p-3">Заголовок EN</th>
                <th className="p-3">Публикации (RU / EN)</th>
                <th className="p-3" title="Выберите, куда публикуем: русский канал, английский или оба. Для EN-канала требуется EN-перевод материала.">Канал</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const pubs = (publications ?? []).filter(
                  (p) => p.content_item_id === item.id,
                );
                const enTr = allTranslations.find(
                  (t) =>
                    t.content_item_id === item.id && t.language === "en",
                );
                const choice = rowChannel[item.id] ?? "ru";
                const ruPub = pubs.find(
                  (p) =>
                    channels.find((c) => c.id === p.channel_id)?.language === "ru",
                );
                return (
                  <tr key={item.id} className="border-b">
                    <td className="p-3 font-medium">#{item.id}</td>
                    <td className="p-3">
                      <button
                        className="font-medium text-primary underline-offset-2 hover:underline"
                        title="Предпросмотр публикации: так пост будет выглядеть в Telegram"
                        onClick={() => {
                          const ru = ruPub ?? pubs[0];
                          void openPreview(
                            item.id,
                            item.title,
                            ru?.id ?? 0,
                            ru?.status ?? "no-publication",
                            "ru",
                          );
                        }}
                      >
                        {item.title}
                      </button>
                    </td>
                    <td className="p-3">
                      {enTr ? (
                        <button
                          className="font-medium text-primary underline-offset-2 hover:underline"
                          title="Предпросмотр публикации на английском языке (текст EN-перевода)"
                          onClick={() => {
                            const enPub = pubs.find(
                              (p) =>
                                channels.find((c) => c.id === p.channel_id)
                                  ?.language === "en",
                            );
                            void openPreview(
                              item.id,
                              enTr.title,
                              enPub?.id ?? 0,
                              enPub?.status ?? "no-publication",
                              "en",
                            );
                          }}
                        >
                          {enTr.title}
                        </button>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="p-3">
                      {pubs.length === 0 && (
                        <span className="text-muted-foreground">—</span>
                      )}
                      {pubs.map((p) => {
                        const ch = channels.find((x) => x.id === p.channel_id);
                        return (
                          <div key={p.id} className="flex items-center gap-2">
                            <span className="text-xs font-medium text-muted-foreground">
                              {(ch?.language ?? "?").toUpperCase()}:
                            </span>
                            <span>{STATUS_RU[p.status] ?? p.status}</span>
                            {canPublish && p.status === "pending" && (
                              <button
                                className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90"
                                title="Одобрить публикацию"
                                onClick={() => void act(p.id, "approve")}
                              >
                                Одобрить
                              </button>
                            )}
                            {canPublish && p.status === "failed" && (
                              <button
                                className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90"
                                title="Повторная доставка"
                                onClick={() => void act(p.id, "retry")}
                              >
                                Повторить
                              </button>
                            )}
                          </div>
                        );
                      })}
                    </td>
                    <td className="p-3">
                      {canPublish && pubs.length === 0 ? (
                        <div className="flex flex-wrap items-center gap-2">
                          <select
                            className="rounded border px-2 py-1 text-sm"
                            value={choice}
                            onChange={(e) =>
                              setRowChannel((d) => ({
                                ...d,
                                [item.id]: e.target.value as "ru" | "en" | "both",
                              }))
                            }
                          >
                            <option value="ru">RU канал</option>
                            <option value="en">
                              EN канал{enTr ? "" : " (нужен перевод)"}
                            </option>
                            <option value="both">Оба канала</option>
                          </select>
                          <button
                            className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90"
                            title="Создаёт публикации для выбранных каналов (manual review). Для EN-канала используется EN-перевод материала."
                            onClick={() =>
                              void publishItem(item.id, choice, enTr?.id ?? null)
                            }
                          >
                            Опубликовать
                          </button>
                        </div>
                      ) : (
                        <span className="text-xs text-muted-foreground">
                          публикации созданы —{" "}
                          <Link
                            href="/content"
                            className="text-primary underline-offset-2 hover:underline"
                          >
                            статусы
                          </Link>
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>

      {/* Telegram-style post preview */}
      {preview && (
        <div
          className="fixed inset-0 z-40 flex items-center justify-center bg-black/50 p-4"
          onClick={() => setPreview(null)}
        >
          <div
            className="max-h-[85vh] w-full max-w-md overflow-auto rounded-lg bg-card p-3 shadow-xl"
            onClick={(e) => e.stopPropagation()}
            data-testid="post-preview"
          >
            <div className="mb-1 flex items-center justify-between text-xs text-muted-foreground">
              <span>Предпросмотр публикации (Telegram)</span>
              <button className="rounded px-1 hover:bg-accent" onClick={() => setPreview(null)}>✕</button>
            </div>
            {preview.photos.length > 0 && (
              <div className="mb-2 space-y-1">
                {preview.photos.map((src, i) => (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img key={i} src={src} alt="фото поста" className="w-full rounded" />
                ))}
              </div>
            )}
            <div className="rounded-lg bg-primary/10 p-3">
              <div className="font-semibold">{preview.title}</div>
              <div className="mt-1 whitespace-pre-wrap text-sm">{renderBody(preview.body)}</div>
            </div>
            <div className="mt-2 text-xs text-muted-foreground">
              Так пост будет отправлен в Telegram. Если фото не загрузилось —
              оно отсутствует в хранилище (публикация уйдёт текстом или
              failed).
            </div>
            {canPublish && (preview.pubStatus === "pending" || preview.pubStatus === "approved") && (
              <div className="mt-2 flex gap-2">
                {preview.pubStatus === "pending" && (
                  <button
                    className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
                    title="Одобрить публикацию. Для материала автоматически создаётся EN-черновик AI-перевода, если его ещё нет."
                    onClick={() => {
                      const id = preview.pubId;
                      setPreview(null);
                      void act(id, "approve");
                    }}
                  >
                    Одобрить
                  </button>
                )}
                {preview.pubStatus === "approved" && (
                  <button
                    className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
                    title="Отправить пост в Telegram немедленно (требуется BOT_TOKEN)."
                    onClick={() => {
                      const id = preview.pubId;
                      setPreview(null);
                      void act(id, "deliver");
                    }}
                  >
                    Отправить сейчас
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
