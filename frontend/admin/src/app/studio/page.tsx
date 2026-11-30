/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount (auth-gated admin page) */
"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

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
}
interface Channel {
  id: number;
  code: string;
  kind: string;
  chat_id: string;
  language: string | null;
  is_active: boolean;
}
interface Publication {
  id: number;
  status: string;
  blocked_reason: string | null;
}

export default function StudioPage() {
  const [items, setItems] = useState<Item[]>([]);
  const [itemId, setItemId] = useState<number | null>(null);
  const [translations, setTranslations] = useState<Translation[]>([]);
  const [language, setLanguage] = useState<"ru" | "en">("en");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const canManage = usePermission("content:manage");

  // Manual photo post creation (MVP-013): text + photo + channel + mode.
  const [channels, setChannels] = useState<Channel[]>([]);
  const [postTitle, setPostTitle] = useState("");
  const [postBody, setPostBody] = useState("");
  const [postLanguage, setPostLanguage] = useState<"ru" | "en">("ru");
  const [postChannel, setPostChannel] = useState<number | "">("");
  const [postMode, setPostMode] = useState<"auto" | "conditional" | "manual_review">("manual_review");
  const [photos, setPhotos] = useState<File[]>([]);
  const [posting, setPosting] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    try {
      const list = await apiFetch<{ items: Item[] }>("/api/v1/content/items");
      setItems(list.items);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const loadTranslations = useCallback(async (uid: number) => {
    setTranslations(await apiFetch<Translation[]>(`/api/v1/content/items/${uid}/translations`));
  }, []);

  useEffect(() => {
    if (!canManage) return;
    apiFetch<Channel[]>("/api/v1/content/channels")
      .then((rows) => setChannels(rows.filter((c) => c.is_active && c.kind === "telegram")))
      .catch(() => {/* channel list is optional for the form; error shown by load() */});
  }, [canManage]);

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
      const where = publication.status === "approved"
        ? "одобрена — доставит бот (с фото, если загружено)"
        : publication.status === "pending"
          ? "ожидает решения (Approve/Reject на странице Content)"
          : `заблокирована гейтами${publication.blocked_reason ? `: ${publication.blocked_reason}` : ""}`;
      setMessage(`Пост #${created.id} создан, публикация ${where}`);
      setError(null);
      setPostTitle("");
      setPostBody("");
      setPhotos([]);
      if (fileInputRef.current) fileInputRef.current.value = "";
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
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
      setError(e instanceof Error ? e.message : "error");
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Студия контента</h1>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-green-600">{message}</div>}
      {canManage && (
        <div className="space-y-2 rounded-lg border p-4">
          <h2 className="font-medium">Новый пост с фото</h2>
          <input
            className="w-full rounded border px-2 py-1 text-sm"
            placeholder="Заголовок поста"
            value={postTitle}
            onChange={(e) => setPostTitle(e.target.value)}
          />
          <textarea
            className="min-h-32 w-full rounded border px-2 py-1 text-sm"
            placeholder="Текст поста. Требуется приписка «независимый дистрибьютор» — без неё гейт auto/conditional заблокирует публикацию."
            value={postBody}
            onChange={(e) => setPostBody(e.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <select
              className="rounded border px-2 py-1"
              value={postLanguage}
              onChange={(e) => setPostLanguage(e.target.value as "ru" | "en")}
            >
              <option value="ru">ru</option>
              <option value="en">en</option>
            </select>
            <select
              className="rounded border px-2 py-1"
              value={postChannel}
              onChange={(e) => setPostChannel(e.target.value ? Number(e.target.value) : "")}
            >
              <option value="">— канал —</option>
              {channels.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.code} ({c.chat_id})
                </option>
              ))}
            </select>
            <select
              className="rounded border px-2 py-1"
              value={postMode}
              onChange={(e) => setPostMode(e.target.value as "auto" | "conditional" | "manual_review")}
            >
              <option value="manual_review">manual review</option>
              <option value="conditional">conditional</option>
              <option value="auto">auto</option>
            </select>
            {/* Native file input is hidden: the browser's "Choose Files /
            No files chosen" text cannot be styled — a primary-styled button
            opens the picker instead. */}
            <input
              ref={fileInputRef}
              className="hidden"
              type="file"
              multiple
              accept="image/jpeg,image/png,image/webp"
              onChange={(e) => setPhotos(Array.from(e.target.files ?? []))}
            />
            <button
              type="button"
              className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
              onClick={() => fileInputRef.current?.click()}
            >
              Выбрать фото
            </button>
            <span className="text-xs text-muted-foreground">
              {photos.length > 0
                ? `выбрано файлов: ${photos.length} (до 10)`
                : "до 10 фото"}
            </span>
          </div>
          <button
            className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            disabled={posting || !postTitle || !postBody}
            onClick={() => void createPhotoPost()}
          >
            {posting ? "Создаём…" : "Создать пост и отправить на публикацию"}
          </button>
        </div>
      )}
      <div className="flex items-center gap-2 text-sm">
        <span>Материал:</span>
        <select
          className="w-80 rounded border px-2 py-1"
          value={itemId ?? ""}
          onChange={(e) => {
            const uid = Number(e.target.value);
            setItemId(uid || null);
            if (uid) void loadTranslations(uid);
          }}
        >
          <option value="">— выберите —</option>
          {items.map((i) => (
            <option key={i.id} value={i.id}>
              #{i.id} [{i.status}] {i.title}
            </option>
          ))}
        </select>
      </div>
      {itemId !== null && canManage && (
        <div className="space-y-2 rounded-lg border p-4">
          <div className="flex items-center gap-2 text-sm">
            <span>Язык перевода:</span>
            <select className="rounded border px-2 py-1" value={language} onChange={(e) => setLanguage(e.target.value as "ru" | "en")}>
              <option value="ru">ru</option>
              <option value="en">en</option>
            </select>
            <span
              className="text-xs text-muted-foreground"
              title="Перевод не должен изменять фактические условия: числа, даты, цены переносятся 1:1 (проверяется автоматически)."
            >
              Перевод не должен изменять фактические условия (ТЗ §7.2-12).
            </span>
            <span
              className="text-xs text-muted-foreground"
              title="При одобрении RU-публикации EN-черновик создаётся автоматически, если перевода ещё нет. Проверьте его здесь и переведите в ready."
            >
              ⓘ При одобрении публикации EN-черновик создаётся автоматически.
            </span>
          </div>
          <input className="w-full rounded border px-2 py-1 text-sm" placeholder="Заголовок перевода" value={title} onChange={(e) => setTitle(e.target.value)} />
          <textarea className="min-h-32 w-full rounded border px-2 py-1 text-sm" placeholder="Текст перевода" value={body} onChange={(e) => setBody(e.target.value)} />
          <button className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50" disabled={aiBusy} onClick={() => void aiDraft()}>
            {aiBusy ? "…" : "AI-перевод"}
          </button>
          <button className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90" onClick={() => void saveTranslation()}>
            Сохранить перевод
          </button>
        </div>
      )}
      {itemId !== null && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">ID</th>
              <th className="py-2">Язык</th>
              <th className="py-2">Заголовок</th>
              <th className="py-2">Статус</th>
            </tr>
          </thead>
          <tbody>
            {translations.map((t) => (
              <tr key={t.id} className="border-b">
                <td className="py-2">{t.id}</td>
                <td className="py-2">{t.language}</td>
                <td className="py-2">{t.title}</td>
                <td className="py-2">{t.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
