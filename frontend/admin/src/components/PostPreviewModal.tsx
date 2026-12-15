"use client";

import { useEffect, useState } from "react";

import { apiFetch, getToken, usePermission } from "@/lib/api";

interface Props {
  itemId: number;
  lang: "ru" | "en";
  pubId: number;
  pubStatus: string;
  fallbackTitle: string;
  onClose: () => void;
  /** Called after approve/deliver so parent lists can refresh. */
  onChanged?: () => void;
}

interface ItemDetail {
  title: string;
  body_text: string;
  creator_mwr_ref_url?: string | null;
}
interface Tr {
  id: number;
  language: string;
  title: string;
  body_text: string;
  status: string;
}
interface Asset {
  id: number;
  content_item_id: number | null;
  rights_status: string;
  file_key: string;
}

// The same RU labels the Studio lists use; the modal shows the live
// status so the person always sees the real state (D-077).
const STATUS_RU: Record<string, string> = {
  approved: "одобрено",
  pending: "ожидает решения",
  published: "опубликовано",
  failed: "ошибка доставки",
  blocked: "заблокировано",
  rejected: "отклонено",
};

function autolink(text: string, mwrRefUrl?: string | null) {
  // D-044: «MWR Life» mentions render as links hidden behind the words
  // (mirrors the Telegram text_link entity), URLs stay plain autolinks.
  // D-059: `[label](url)` renders as the label with the URL behind it.
  const parts = text.split(
    /(\[[^\]\n]+\]\(https?:\/\/[^\s()]+\)|https?:\/\/\S+|MWR Life)/g,
  );
  return parts.map((part, i) => {
    const hiddenLink = /^\[([^\]\n]+)\]\((https?:\/\/[^\s()]+)\)$/.exec(part);
    if (hiddenLink) {
      return (
        <a
          key={i}
          href={hiddenLink[2]}
          target="_blank"
          rel="noreferrer"
          title={hiddenLink[2]}
          className="text-primary underline underline-offset-2"
        >
          {hiddenLink[1]}
        </a>
      );
    }
    if (/^https?:\/\/\S+$/.test(part)) {
      return (
        <a key={i} href={part} target="_blank" rel="noreferrer" className="text-primary underline">
          {part}
        </a>
      );
    }
    if (part === "MWR Life" && mwrRefUrl) {
      return (
        <a key={i} href={mwrRefUrl} target="_blank" rel="noreferrer" className="text-primary underline">
          {part}
        </a>
      );
    }
    return part;
  });
}

export default function PostPreviewModal({
  itemId,
  lang,
  pubId,
  pubStatus,
  fallbackTitle,
  onClose,
  onChanged,
}: Props) {
  const [main, setMain] = useState<{ title: string; body: string }>({
    title: fallbackTitle,
    body: "Загрузка…",
  });
  const [photos, setPhotos] = useState<string[]>([]);
  const [hasVideo, setHasVideo] = useState(false);  // D-061
  const [mwrRefUrl, setMwrRefUrl] = useState<string | null>(null);
  const [status, setStatus] = useState(pubStatus);
  // D-077: the live status of the row and of its other-language pair.
  // The list the page was rendered with may already be stale: the bot
  // poller delivers approved posts in the background, so the «Отправить
  // сейчас» button must be decided by the CURRENT server status.
  const [pairStatus, setPairStatus] = useState<string | null>(null);
  // D-077 (review): the action buttons are hidden until the live status
  // has settled — a click into the stale view could approve an already
  // approved row or miss the pair flag of the delivery.
  const [statusLoaded, setStatusLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const canPublish = usePermission("content:publish");

  useEffect(() => {
    let cancelled = false;
    const urls: string[] = [];

    async function load() {
      try {
        const item = await apiFetch<ItemDetail>(`/api/v1/content/items/${itemId}`);
        const trs = await apiFetch<Tr[]>(`/api/v1/content/items/${itemId}/translations`);
        // Mirror the delivery composition (services/content.py): confirmed
        // assets only, NEWEST first, up to 10. The file endpoint requires
        // content:read — the fetch must carry the Bearer header (a bare
        // fetch silently dropped every photo from the preview).
        const assets = await apiFetch<Asset[]>(
          `/api/v1/media/assets?content_item_id=${itemId}`,
        );
        const confirmed = assets.filter((a) => a.rights_status === "confirmed");
        setHasVideo(confirmed.some((a) => /\.mp4$/i.test(a.file_key)));
        const mine = confirmed
          // A video has no preview picture here: the note below stands for it.
          .filter((a) => !/\.mp4$/i.test(a.file_key))
          .sort((a, b) => b.id - a.id)
          .slice(0, 10);
        const token = getToken();
        for (const a of mine) {
          const r = await fetch(`/api/v1/content/media/${a.id}/file`, {
            headers: token ? { Authorization: `Bearer ${token}` } : undefined,
          });
          if (r.ok) urls.push(URL.createObjectURL(await r.blob()));
        }
        if (cancelled) {
          urls.forEach((u) => URL.revokeObjectURL(u));
          return;
        }
        const enTr = trs.find((t) => t.language === "en");
        const useEn = lang === "en" && enTr;
        // D-044: mirror the delivery — the [[MWR]] token expands into the
        // WORDS «MWR Life» with the referral link hidden behind them.
        const refUrl = item.creator_mwr_ref_url ?? null;
        const rawBody = useEn ? enTr.body_text : item.body_text;
        const bodyText = rawBody.replaceAll("[[MWR]]", "MWR Life");
        setMwrRefUrl(refUrl);
        setMain(
          useEn
            ? { title: enTr.title, body: bodyText }
            : { title: item.title, body: bodyText },
        );
        setPhotos(urls);
        setError(null);
      } catch (e) {
        if (!cancelled) {
          setMain({ title: fallbackTitle, body: e instanceof Error ? e.message : "ошибка" });
          setError(e instanceof Error ? e.message : "ошибка");
        }
      }
    }

    void load();
    return () => {
      cancelled = true;
      urls.forEach((u) => URL.revokeObjectURL(u));
    };
     
  }, [itemId, lang, fallbackTitle]);

  async function refreshStatus() {
    if (pubId <= 0) {
      setStatusLoaded(true);
      return;
    }
    try {
      const row = await apiFetch<{
        status: string;
        pair_id: number | null;
        pair_status: string | null;
      }>(`/api/v1/content/publications/${pubId}`);
      setStatus(row.status);
      setPairStatus(row.pair_status);
      setError(null);
    } catch {
      /* the row may be gone (deleted material): keep the current view */
    } finally {
      setStatusLoaded(true);
    }
  }

  useEffect(() => {
    void refreshStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pubId]);

  async function doAction(action: "approve" | "deliver" | "reject") {
    setBusy(true);
    try {
      const res = await apiFetch<
        { status?: string; pair?: { status: string } | null } | null
      >(
        `/api/v1/content/publications/${pubId}/${action}${
          action === "deliver" && pairStatus === "approved" ? "?pair=true" : ""
        }`,
        { method: "POST" },
      );
      if (action === "approve") {
        setStatus("approved");
        // The other language's pending row may have been approved by this
        // request (the pair) — re-read the live statuses.
        await refreshStatus();
      }
      // The server reports the row's real status: a post whose text was
      // edited after approval is blocked at delivery, not published.
      if (action === "deliver" && res?.status) {
        setStatus(res.status);
        if (res.pair?.status) setPairStatus(res.pair.status);
      }
      if (action === "reject") setStatus("rejected");
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
      // The action failed (e.g. the row is no longer approved — the bot
      // delivered it in between): re-read the live status so the buttons
      // reflect reality instead of staying stuck.
      await refreshStatus();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-40 flex items-center justify-center bg-black/50 p-4"
      onClick={onClose}
    >
      <div
        className="max-h-[85vh] w-full max-w-md overflow-auto rounded-lg bg-card p-3 shadow-xl"
        onClick={(e) => e.stopPropagation()}
        data-testid="post-preview"
      >
        <div className="mb-1 flex items-center justify-between text-xs text-muted-foreground">
          <span>Предпросмотр публикации (Telegram)</span>
          <button className="rounded px-1 hover:bg-accent" onClick={onClose}>✕</button>
        </div>
        {hasVideo && (
          <div className="mb-2 rounded bg-muted/40 p-2 text-xs">
            В посте есть видео: в Telegram оно идёт первым, а подпись — под
            ним.
          </div>
        )}
        {photos.length > 0 && (
          <div className="mb-2 space-y-1">
            {photos.map((src, i) => (
              // eslint-disable-next-line @next/next/no-img-element
              <img key={i} src={src} alt="фото поста" className="w-full rounded" />
            ))}
          </div>
        )}
        <div className="rounded-lg bg-primary/10 p-3">
          <div className="font-semibold">{main.title}</div>
          <div className="mt-1 whitespace-pre-wrap text-sm">
            {autolink(main.body, mwrRefUrl)}
          </div>
        </div>
        {error && <div className="mt-2 text-xs text-destructive">{error}</div>}
        <div className="mt-2 text-xs text-muted-foreground">
          Так пост будет отправлен в Telegram: фото первым, под ним одним
          блоком — заголовок и текст. Фото показываются подтверждённые
          (последние загруженные — первыми, до 10). Если фото не загрузилось
          — публикация уйдёт текстом или failed.
        </div>
        {pubId > 0 && (
          <div className="mt-2 text-xs text-muted-foreground">
            Статус: {STATUS_RU[status] ?? status}
            {pairStatus === "approved" && status !== "approved" && (
              <> · вторая языковая версия: одобрена, ждёт доставки</>
            )}
          </div>
        )}
        {canPublish && pubId > 0 && statusLoaded && (
          <div className="mt-2 flex gap-2">
            {status === "pending" && (
              <>
                <button
                  className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                  disabled={busy}
                  title="Одобрить публикацию. Для материала автоматически создаётся EN-черновик AI-перевода, если его ещё нет."
                  onClick={() => void doAction("approve")}
                >
                  Одобрить
                </button>
                <button
                  className="rounded-full bg-destructive px-3 py-1 text-sm text-white hover:opacity-90 disabled:opacity-50"
                  disabled={busy}
                  onClick={() => void doAction("reject")}
                >
                  Отклонить
                </button>
              </>
            )}
            {status === "approved" && (
              <button
                className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                disabled={busy}
                title={
                  pairStatus === "approved"
                    ? "Отправить русскую и английскую публикации сейчас (требуется BOT_TOKEN)."
                    : "Отправить пост в Telegram немедленно (требуется BOT_TOKEN)."
                }
                onClick={() => void doAction("deliver")}
              >
                {pairStatus === "approved"
                  ? "Отправить сейчас (RU и EN)"
                  : "Отправить сейчас"}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
