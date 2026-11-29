/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount (auth-gated admin page) */
"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

interface Channel {
  id: number;
  code: string;
  kind: string;
  chat_id: string;
  language: string | null;
  is_active: boolean;
  publish_from: string | null;
  publish_to: string | null;
}

/** Is the channel inside its delivery window right now (UTC)? */
function inWindow(c: Channel): boolean {
  // Also treats undefined (old API builds without the field) as
  // round-the-clock — never crash on a stale backend.
  if (!c.publish_from || !c.publish_to) return true;
  const now = new Date();
  const utc = now.getUTCHours() * 60 + now.getUTCMinutes();
  const [fh, fm] = c.publish_from.split(":").map(Number);
  const [th, tm] = c.publish_to.split(":").map(Number);
  return utc >= fh * 60 + fm && utc < th * 60 + tm;
}

export default function SchedulerPage() {
  const [channels, setChannels] = useState<Channel[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<number, { from: string; to: string }>>({});
  const [saving, setSaving] = useState<number | null>(null);
  const canManage = usePermission("content:manage");

  const load = useCallback(async () => {
    try {
      const rows = await apiFetch<Channel[]>("/api/v1/content/channels");
      setChannels(rows);
      setDrafts(
        Object.fromEntries(
          rows.map((c) => [
            c.id,
            {
              from: (c.publish_from ?? "00:00").slice(0, 5),
              to: (c.publish_to ?? "00:00").slice(0, 5),
            },
          ]),
        ),
      );
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function saveWindow(c: Channel) {
    const draft = drafts[c.id];
    setSaving(c.id);
    try {
      await apiFetch(`/api/v1/content/channels/${c.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          publish_from: `${draft.from}:00`,
          publish_to: `${draft.to}:00`,
        }),
      });
      setMessage(`Окно канала ${c.code} сохранено (UTC)`);
      setError(null);
      await load();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setSaving(null);
    }
  }

  async function clearWindow(c: Channel) {
    setSaving(c.id);
    try {
      await apiFetch(`/api/v1/content/channels/${c.id}`, {
        method: "PATCH",
        body: JSON.stringify({ publish_from: "00:00:00", publish_to: "23:59:59" }),
      });
      setMessage(`Канал ${c.code}: круглосуточная доставка`);
      setError(null);
      await load();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setSaving(null);
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Планировщик публикаций</h1>
      <p className="max-w-3xl text-sm text-muted-foreground">
        Окно доставки задаётся на канал: бот доставляет одобренные публикации
        только внутри окна (время UTC). Вне окна публикация остаётся в статусе
        «одобрено» и уйдёт при открытии окна. Пустые границы — круглосуточная
        доставка.
      </p>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-green-600">{message}</div>}
      {channels && (
        <div className="overflow-hidden rounded-lg border bg-card shadow-sm">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="p-3">Канал</th>
                <th className="p-3">Chat ID</th>
                <th className="p-3">Статус доставки</th>
                <th className="p-3">Окно (UTC)</th>
              </tr>
            </thead>
            <tbody>
              {channels.map((c) => (
                <tr key={c.id} className="border-b">
                  <td className="p-3 font-medium">
                    {c.code}
                    {!c.is_active && (
                      <span className="ml-2 rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
                        неактивен
                      </span>
                    )}
                  </td>
                  <td className="p-3 text-muted-foreground">{c.chat_id}</td>
                  <td className="p-3">
                    {c.publish_from === null ? (
                      <span className="rounded bg-secondary px-2 py-0.5 text-xs text-secondary-foreground">
                        круглосуточно
                      </span>
                    ) : inWindow(c) ? (
                      <span className="rounded bg-green-100 px-2 py-0.5 text-xs text-green-700">
                        в окне
                      </span>
                    ) : (
                      <span className="rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-700">
                        вне окна
                      </span>
                    )}
                  </td>
                  <td className="p-3">
                    {canManage ? (
                      <div className="flex items-center gap-2">
                        <input
                          type="time"
                          className="rounded border px-2 py-1 text-sm"
                          value={drafts[c.id]?.from ?? ""}
                          onChange={(e) =>
                            setDrafts((d) => ({
                              ...d,
                              [c.id]: { ...d[c.id], from: e.target.value },
                            }))
                          }
                        />
                        <span className="text-muted-foreground">—</span>
                        <input
                          type="time"
                          className="rounded border px-2 py-1 text-sm"
                          value={drafts[c.id]?.to ?? ""}
                          onChange={(e) =>
                            setDrafts((d) => ({
                              ...d,
                              [c.id]: { ...d[c.id], to: e.target.value },
                            }))
                          }
                        />
                        <button
                          className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                          disabled={saving === c.id}
                          onClick={() => void saveWindow(c)}
                        >
                          {saving === c.id ? "…" : "Сохранить"}
                        </button>
                        {c.publish_from !== null && (
                          <button
                            className="rounded border px-2 py-1 text-xs text-muted-foreground hover:bg-accent disabled:opacity-50"
                            disabled={saving === c.id}
                            onClick={() => void clearWindow(c)}
                          >
                            снять окно
                          </button>
                        )}
                      </div>
                    ) : (
                      <span className="text-muted-foreground">
                        {c.publish_from?.slice(0, 5)} — {c.publish_to?.slice(0, 5)}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
