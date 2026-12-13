"use client";

// D-052 (owner decision 08.12.2026): the consultations queue. A request
// made in the bot is «Новая» until a responsible employee marks it handled.
// D-066 (owner, 09.12.2026): the queue follows the bot survey — a row
// shows the booked Zoom consultation and the person's answers to the survey.

import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch, usePermission } from "@/lib/api";

type Consultation = {
  id: number;
  user_id: number;
  user_name?: string | null;
  telegram_username?: string | null;
  telegram_user_id?: number | null;
  locale?: string | null;
  country_code?: string | null;
  country_name?: string | null;
  status: string;
  summary?: string | null;
  note?: string | null;
  created_at: string;
  interests: string[];
  open_requests?: number;
  consultation_date?: string | null;
  outcome?: string | null;
  survey: { question: string; answer: string }[];
};

const AMBER = "bg-amber-500/15 text-amber-700 dark:text-amber-400";

// D-067 (owner, 09.12.2026): what the consultation ended with. A request
// is not marked «handled» until one of these is chosen.
const OUTCOMES: { code: string; label: string }[] = [
  { code: "presentation", label: "Презентация" },
  { code: "come_back_later", label: "Вернуться позже" },
  { code: "in_progress", label: "В работе" },
  { code: "payment", label: "Оплата" },
  { code: "team_member", label: "Член команды" },
];
const outcomeLabel = (code: string | null | undefined) =>
  OUTCOMES.find((o) => o.code === code)?.label ?? null;

function when(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  const minutes = Math.round(diff / 60000);
  if (minutes < 1) return "только что";
  if (minutes < 60) return `${minutes} мин назад`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} ч назад`;
  return new Date(iso).toLocaleString("ru-RU", {
    day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  });
}

// The client's UTC offset travels in the request summary
// ("Zoom consultation 2026-12-11 13:00 (UTC+3)").
function zoneOf(c: Consultation): string | null {
  const found = /\(UTC[+\-−]\d+\)/.exec(c.summary ?? "");
  return found ? found[0].slice(1, -1).replace("−", "-") : null;
}

function zoomWhen(c: Consultation): string | null {
  if (!c.consultation_date) return null;
  const local = new Date(c.consultation_date);
  const zone = zoneOf(c);
  // The stored moment is the client's wall-clock time: show it as is.
  const pad = (n: number) => String(n).padStart(2, "0");
  const text = `${pad(local.getDate())}.${pad(local.getMonth() + 1)}.${local.getFullYear()} ${pad(local.getHours())}:${pad(local.getMinutes())}`;
  return zone ? `${text} (время клиента, ${zone})` : `${text} (время клиента)`;
}

function telegramLink(c: Consultation): string | null {
  if (c.telegram_username) return `https://t.me/${c.telegram_username}`;
  if (c.telegram_user_id) return `tg://user?id=${c.telegram_user_id}`;
  return null;
}

export default function ConsultationsPage() {
  const canRead = usePermission("leads:read");
  const canHandle = usePermission("funnel:write");
  const [status, setStatus] = useState<"new" | "handled">("new");
  const [items, setItems] = useState<Consultation[] | null>(null);
  const [counts, setCounts] = useState<{ new: number; handled: number }>({
    new: 0, handled: 0,
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  // Only the latest request may paint the screen (fast tab switches).
  const latest = useRef(0);
  // D-056: «Удалить» asks for a second click before the row is erased.
  const [confirmDelete, setConfirmDelete] = useState<number | null>(null);
  // D-067: the result chosen in the row (a «new» request keeps it here
  // until it is marked handled; a handled row saves the change at once).
  const [outcomes, setOutcomes] = useState<Record<number, string>>({});

  const load = useCallback(async (tab: "new" | "handled" = status) => {
    const request = ++latest.current;
    setConfirmDelete(null); // a refresh cancels a pending delete confirm
    try {
      const [rows, fresh, done] = await Promise.all([
        apiFetch<{ items: Consultation[] }>(
          `/api/v1/consultations?status=${tab}&limit=200`,
        ),
        apiFetch<{ total: number }>("/api/v1/consultations?status=new&limit=1"),
        apiFetch<{ total: number }>("/api/v1/consultations?status=handled&limit=1"),
      ]);
      if (request !== latest.current) return;
      setItems(rows.items);
      setOutcomes(Object.fromEntries(
        rows.items.filter((c) => c.outcome).map((c) => [c.id, c.outcome as string]),
      ));
      setCounts({ new: fresh.total, handled: done.total });
      setError(null);
    } catch (e) {
      if (request !== latest.current) return;
      setItems(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }, [status]);

  useEffect(() => {
    const wanted = new URLSearchParams(window.location.search).get("status");
    const tab = wanted === "handled" ? "handled" : "new";
    setStatus(tab);
    if (canRead) void load(tab);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canRead]);

  async function mark(id: number, next: "new" | "handled") {
    setBusy(id);
    try {
      // D-067: the result travels with «handled» (the server refuses a
      // consultation without one); «new» again clears it.
      const outcome = next === "handled" ? outcomes[id] : undefined;
      await apiFetch(`/api/v1/consultations/${id}`, {
        method: "PATCH", body: JSON.stringify({ status: next, outcome }),
      });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusy(null);
    }
  }

  async function remove(id: number) {
    setBusy(id);
    try {
      await apiFetch(`/api/v1/consultations/${id}`, { method: "DELETE" });
      setConfirmDelete(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusy(null);
    }
  }

  function switchTab(tab: "new" | "handled") {
    setStatus(tab);
    void load(tab);
  }

  const tabClass = (active: boolean) =>
    `rounded-full px-3 py-1 text-sm ${
      active ? "bg-primary text-primary-foreground" : "border hover:bg-accent"
    }`;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-xl font-semibold">Консультации</h1>
        <p className="text-sm text-muted-foreground">
          Люди, которые записались на консультацию в боте. В строке —
          назначенные дата и время (время клиента) и ответы человека на
          вопросы бота. Новые заявки выделены цветом, пока сотрудник не
          отметит их обработанными.
        </p>
      </div>

      {canRead ? (
        <>
          <div className="flex gap-2">
            <button className={tabClass(status === "new")} onClick={() => switchTab("new")}>
              Новые
              {counts.new > 0 && (
                <span className={`ml-2 rounded-full px-2 ${AMBER}`}>{counts.new}</span>
              )}
            </button>
            <button className={tabClass(status === "handled")} onClick={() => switchTab("handled")}>
              Обработанные
              <span className="ml-2 rounded-full bg-muted px-2">{counts.handled}</span>
            </button>
          </div>

          {error && <div className="text-sm text-destructive">{error}</div>}
          {items && items.length === 0 && (
            <div className="text-sm text-muted-foreground">
              {status === "new"
                ? "Новых запросов нет."
                : "Обработанных запросов пока нет."}
            </div>
          )}

          {items && items.length > 0 && (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left text-muted-foreground">
                  <th className="py-2">Кто</th>
                  <th className="py-2">Консультация в Zoom</th>
                  <th className="py-2">Ответы на вопросы бота</th>
                  <th className="py-2">Заметка</th>
                  <th className="py-2">Результат консультации</th>
                  <th className="py-2">Статус</th>
                  {canHandle && <th className="py-2">Действие</th>}
                </tr>
              </thead>
              <tbody>
                {items.map((c) => {
                  const isNew = c.status === "new";
                  const link = telegramLink(c);
                  return (
                    <tr
                      key={c.id}
                      data-testid={`consultation-${c.id}`}
                      className={`border-b ${
                        isNew ? "border-l-4 border-l-amber-500 bg-amber-500/10" : ""
                      }`}
                    >
                      <td className="py-2">
                        <div className="font-medium">
                          {c.user_name ?? `Участник #${c.user_id}`}
                        </div>
                        {link && (
                          <a
                            href={link}
                            target="_blank"
                            rel="noreferrer"
                            className="text-xs text-primary underline-offset-2 hover:underline"
                          >
                            {c.telegram_username
                              ? `@${c.telegram_username}`
                              : `написать в Telegram`}
                          </a>
                        )}
                        {c.locale && (
                          <div className="text-xs text-muted-foreground">
                            язык: {c.locale.toUpperCase()}
                          </div>
                        )}
                        {c.country_name && (
                          <div className="text-xs text-muted-foreground">
                            страна: {c.country_name}
                          </div>
                        )}
                      </td>
                      <td className="py-2 align-top">
                        {zoomWhen(c) ? (
                          <div>{zoomWhen(c)}</div>
                        ) : (
                          <span className="text-muted-foreground">время не выбрано</span>
                        )}
                        <div
                          className="text-xs text-muted-foreground"
                          title={new Date(c.created_at).toLocaleString("ru-RU")}
                        >
                          заявка {when(c.created_at)}
                        </div>
                      </td>
                      <td className="max-w-xl py-2 align-top">
                        {c.survey.length === 0 && (
                          <span className="text-muted-foreground">опрос не пройден</span>
                        )}
                        <dl className="space-y-0.5">
                          {c.survey.map((item, index) => (
                            <div key={`${c.id}-${index}`} className="flex gap-1 text-xs">
                              <dt className="shrink-0 text-muted-foreground">{item.question}:</dt>
                              <dd>{item.answer}</dd>
                            </div>
                          ))}
                        </dl>
                      </td>
                      <td className="py-2">{c.note || "—"}</td>
                      <td className="py-2 align-top">
                        {canHandle ? (
                          <select
                            className="rounded border bg-background px-2 py-1 text-sm"
                            value={outcomes[c.id] ?? ""}
                            disabled={busy === c.id}
                            title="Чем закончилась консультация"
                            onChange={(e) => {
                              const code = e.target.value;
                              setOutcomes((current) => ({ ...current, [c.id]: code }));
                              // A handled row keeps its result current at once.
                              if (!isNew && code) {
                                setBusy(c.id);
                                apiFetch(`/api/v1/consultations/${c.id}`, {
                                  method: "PATCH",
                                  body: JSON.stringify({ status: "handled", outcome: code }),
                                })
                                  .then(() => load())
                                  .catch((e2) =>
                                    setError(e2 instanceof Error ? e2.message : "ошибка"),
                                  )
                                  .finally(() => setBusy(null));
                              }
                            }}
                          >
                            <option value="">— выберите —</option>
                            {OUTCOMES.map((o) => (
                              <option key={o.code} value={o.code}>{o.label}</option>
                            ))}
                          </select>
                        ) : (
                          outcomeLabel(c.outcome) ?? "—"
                        )}
                      </td>
                      <td className="py-2">
                        <span className={`rounded-full px-2 py-0.5 text-xs ${isNew ? AMBER : "bg-muted"}`}>
                          {isNew ? "Новая" : "Обработана"}
                        </span>
                        {isNew && (c.open_requests ?? 1) > 1 && (
                          <span className="ml-1 text-xs text-muted-foreground">
                            заявок: {c.open_requests}
                          </span>
                        )}
                      </td>
                      {canHandle && (
                        <td className="py-2">
                          <button
                            className="rounded-full border px-3 py-1 text-sm hover:bg-accent disabled:opacity-50"
                            // D-067: no result chosen — the consultation is not handled.
                            disabled={busy === c.id || (isNew && !outcomes[c.id])}
                            title={isNew && !outcomes[c.id] ? "Сначала выберите результат консультации" : undefined}
                            onClick={() => void mark(c.id, isNew ? "handled" : "new")}
                          >
                            {isNew ? "Обработана" : "Вернуть в новые"}
                          </button>
                          <button
                            className="ml-2 rounded-full border border-destructive px-3 py-1 text-sm text-destructive hover:bg-destructive/10 disabled:opacity-50"
                            disabled={busy === c.id}
                            title="Удалить запись о консультации безвозвратно"
                            onClick={() =>
                              confirmDelete === c.id
                                ? void remove(c.id)
                                : setConfirmDelete(c.id)
                            }
                          >
                            {confirmDelete === c.id ? "Точно удалить?" : "Удалить"}
                          </button>
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </>
      ) : (
        <div className="text-sm text-muted-foreground">
          Нет права на просмотр списка консультаций.
        </div>
      )}
    </div>
  );
}
