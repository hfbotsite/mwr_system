/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount (auth-gated admin page) */
"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, apiFetch, usePermission } from "@/lib/api";

interface Source {
  id: number;
  code: string;
  name: string;
  kind: string;
  url: string | null;
  is_active: boolean;
}
interface Item {
  id: number;
  title: string;
  status: string;
  topic: string | null;
  audience: string | null;
  language: string | null;
}
interface Expense {
  id: number;
  share_link_id: number;
  amount: string;
  currency: string;
  expense_date: string;
  note: string | null;
}

interface Publication {
  id: number;
  content_item_id: number;
  channel_id: number;
  mode: string;
  status: string;
  blocked_reason: string | null;
}

const SOURCES_LIST = ["instagram", "facebook", "tiktok", "youtube", "telegram", "seo", "forum", "other"];

export default function ContentPage() {
  const [sources, setSources] = useState<Source[] | null>(null);
  const [items, setItems] = useState<{ total: number; items: Item[] } | null>(null);
  const [publications, setPublications] = useState<Publication[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const [srcCode, setSrcCode] = useState("");
  const [srcName, setSrcName] = useState("");
  const [srcUrl, setSrcUrl] = useState("");

  const [itemTitle, setItemTitle] = useState("");
  const [itemBody, setItemBody] = useState("");
  const [itemAttribution, setItemAttribution] = useState(false);

  const [pubItem, setPubItem] = useState("");
  const [pubChannel, setPubChannel] = useState("");
  const [pubMode, setPubMode] = useState<"auto" | "conditional" | "manual_review">("manual_review");
  const [expenses, setExpenses] = useState<Expense[] | null>(null);
  const [expLink, setExpLink] = useState("");
  const [expAmount, setExpAmount] = useState("");
  const [expCurrency, setExpCurrency] = useState("EUR");
  const [expDate, setExpDate] = useState("");
  const [expNote, setExpNote] = useState("");

  const canManage = usePermission("content:manage");
  const canPublish = usePermission("content:publish");

  const load = useCallback(async () => {
    try {
      const [s, i, p] = await Promise.all([
        apiFetch<Source[]>("/api/v1/content/sources"),
        apiFetch<{ total: number; items: Item[] }>("/api/v1/content/items"),
        apiFetch<{ total: number; items: Publication[] }>("/api/v1/content/publications"),
      ]);
      setSources(s);
      setItems(i);
      setPublications(p.items);
      setExpenses(await apiFetch<Expense[]>("/api/v1/content/expenses"));
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "error");
    }
  }, []);

  const loadExpenses = useCallback(async () => {
    setExpenses(await apiFetch<Expense[]>("/api/v1/content/expenses"));
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function run(fn: () => Promise<unknown>, okMessage?: string) {
    try {
      await fn();
      setMessage(okMessage ?? null);
      setError(null);
      await load();
    } catch (e) {
      setMessage(null);
      setError(e instanceof ApiError ? e.message : "error");
    }
  }

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Контент-интеллект</h1>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-green-600">{message}</div>}

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Источники (реестр D-009 — изначально пуст)</h2>
        {sources && (
          <ul className="mb-3 text-sm">
            {sources.map((s) => (
              <li key={s.id}>
                <span className="font-medium">{s.code}</span> — {s.name} ({s.kind},{" "}
                {s.is_active ? "активен" : "выключен"})
              </li>
            ))}
          </ul>
        )}
        {canManage && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <input className="w-28 rounded border px-2 py-1" placeholder="Код" value={srcCode} onChange={(e) => setSrcCode(e.target.value)} />
            <input className="w-48 rounded border px-2 py-1" placeholder="Название" value={srcName} onChange={(e) => setSrcName(e.target.value)} />
            <select className="rounded border px-2 py-1" value={SOURCES_LIST.includes(srcUrl) ? srcUrl : ""} onChange={(e) => setSrcUrl(e.target.value)}>
              <option value="">— источник трафика —</option>
              {SOURCES_LIST.map((s) => <option key={s}>{s}</option>)}
            </select>
            <input className="w-64 rounded border px-2 py-1" placeholder="URL (rss)" value={srcUrl} onChange={(e) => setSrcUrl(e.target.value)} />
            <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void run(async () => {
              await apiFetch("/api/v1/content/sources", { method: "POST", body: JSON.stringify({ code: srcCode, name: srcName, kind: "rss", url: srcUrl || null }) });
              setSrcCode(""); setSrcName(""); setSrcUrl("");
            }, "Источник добавлен")}>Добавить</button>
          </div>
        )}
        {canManage && sources && sources.length > 0 && (
          <button className="mt-2 rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90" onClick={() => void run(async () => {
            await apiFetch("/api/v1/content/pipeline/ingest", { method: "POST", body: JSON.stringify({}) });
          }, "Ingestion выполнен")}>Запустить ingestion (rss)</button>
        )}
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Материалы</h2>
        {canManage && (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
            <input className="w-72 rounded border px-2 py-1" placeholder="Заголовок" value={itemTitle} onChange={(e) => setItemTitle(e.target.value)} />
            <input className="w-96 rounded border px-2 py-1" placeholder="Текст (приписка «независимый дистрибьютор» обязательна для auto/conditional)" value={itemBody} onChange={(e) => setItemBody(e.target.value)} />
            <label className="flex items-center gap-1 text-xs">
              <input type="checkbox" checked={itemAttribution} onChange={(e) => { setItemAttribution(e.target.checked); if (e.target.checked) setItemBody((b) => b + " Материал подготовлен независимым дистрибьютором MWR Life."); }} />
              добавить приписку
            </label>
            <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void run(async () => {
              await apiFetch("/api/v1/content/items", { method: "POST", body: JSON.stringify({ title: itemTitle, body_text: itemBody, language: "ru" }) });
              setItemTitle(""); setItemBody(""); setItemAttribution(false);
            }, "Материал создан")}>Создать</button>
          </div>
        )}
        {items && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">ID</th><th className="py-2">Заголовок</th><th className="py-2">Статус</th><th className="py-2">Тема</th><th className="py-2">Аудитория</th>
              </tr>
            </thead>
            <tbody>
              {items.items.map((i) => (
                <tr key={i.id} className="border-b">
                  <td className="py-2">{i.id}</td>
                  <td className="py-2">{i.title}</td>
                  <td className="py-2">{i.status}</td>
                  <td className="py-2">{i.topic ?? "—"}</td>
                  <td className="py-2">{i.audience ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Публикации (Auto / Conditional / Manual Review)</h2>
        {canPublish && (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
            <input className="w-28 rounded border px-2 py-1" placeholder="ID материала" value={pubItem} onChange={(e) => setPubItem(e.target.value)} />
            <input className="w-28 rounded border px-2 py-1" placeholder="ID канала" value={pubChannel} onChange={(e) => setPubChannel(e.target.value)} />
            <select className="rounded border px-2 py-1" value={pubMode} onChange={(e) => setPubMode(e.target.value as "auto" | "conditional" | "manual_review")}>
              <option value="manual_review">manual review</option>
              <option value="conditional">conditional</option>
              <option value="auto">auto</option>
            </select>
            <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void run(async () => {
              const created = await apiFetch<Publication>("/api/v1/content/publications", { method: "POST", body: JSON.stringify({ content_item_id: Number(pubItem), channel_id: Number(pubChannel), mode: pubMode }) });
              if (created.status === "pending") {
                await apiFetch(`/api/v1/content/publications/${created.id}/approve`, { method: "POST" });
              }
            }, "Публикация отправлена (если approved — доставит бот)")}>Опубликовать</button>
          </div>
        )}
        {publications && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">ID</th><th className="py-2">Материал</th><th className="py-2">Канал</th><th className="py-2">Режим</th><th className="py-2">Статус</th><th className="py-2">Причина</th>
                {canPublish && <th className="py-2">Действия</th>}
              </tr>
            </thead>
            <tbody>
              {publications.map((p) => (
                <tr key={p.id} className="border-b">
                  <td className="py-2">{p.id}</td>
                  <td className="py-2">{p.content_item_id}</td>
                  <td className="py-2">{p.channel_id}</td>
                  <td className="py-2">{p.mode}</td>
                  <td className="py-2">{p.status}</td>
                  <td className="py-2">{p.blocked_reason ?? "—"}</td>
                  {canPublish && (
                    <td className="py-2">
                      {p.status === "pending" && (
                        <div className="flex gap-1">
                          <button className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90" title="Одобрить публикацию. Для материала автоматически создаётся EN-черновик AI-перевода, если его ещё нет (несколько секунд)." onClick={() => void run(async () => {
                            await apiFetch(`/api/v1/content/publications/${p.id}/approve`, { method: "POST" });
                          })}>Одобрить</button>
                          <button className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90" onClick={() => void run(async () => {
                            await apiFetch(`/api/v1/content/publications/${p.id}/reject`, { method: "POST" });
                          })}>Отклонить</button>
                        </div>
                      )}
                      {p.status === "failed" && (
                        <button className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90" onClick={() => void run(async () => {
                          await apiFetch(`/api/v1/content/publications/${p.id}/retry`, { method: "POST" });
                        }, "Публикация возвращена в очередь доставки")}>Повторить</button>
                      )}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">
          Расходы кампаний (append-only, D-013 interim — исходная валюта без пересчёта)
        </h2>
        {canManage && (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
            <input className="w-28 rounded border px-2 py-1" placeholder="ID ссылки" value={expLink} onChange={(e) => setExpLink(e.target.value)} />
            <input className="w-24 rounded border px-2 py-1" placeholder="Сумма" value={expAmount} onChange={(e) => setExpAmount(e.target.value)} />
            <select className="rounded border px-2 py-1" value={expCurrency} onChange={(e) => setExpCurrency(e.target.value)}>
              {["EUR", "USD", "RUB", "AED", "GBP", "TRY", "CNY"].map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
            <input className="w-36 rounded border px-2 py-1" type="date" value={expDate} onChange={(e) => setExpDate(e.target.value)} />
            <input className="w-56 rounded border px-2 py-1" placeholder="Примечание" value={expNote} onChange={(e) => setExpNote(e.target.value)} />
            <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void run(async () => {
              await apiFetch("/api/v1/content/expenses", { method: "POST", body: JSON.stringify({ share_link_id: Number(expLink), amount: expAmount, currency: expCurrency, expense_date: expDate || "2026-11-24", note: expNote || undefined }) });
              setExpAmount(""); setExpNote("");
              await loadExpenses();
            }, "Расход добавлен")}>Добавить расход</button>
          </div>
        )}
        {expenses && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">ID</th><th className="py-2">Ссылка</th><th className="py-2">Сумма</th><th className="py-2">Валюта</th><th className="py-2">Дата</th><th className="py-2">Примечание</th>
              </tr>
            </thead>
            <tbody>
              {expenses.map((x) => (
                <tr key={x.id} className="border-b">
                  <td className="py-2">{x.id}</td>
                  <td className="py-2">{x.share_link_id}</td>
                  <td className="py-2">{x.amount}</td>
                  <td className="py-2">{x.currency}</td>
                  <td className="py-2">{x.expense_date}</td>
                  <td className="py-2">{x.note ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
