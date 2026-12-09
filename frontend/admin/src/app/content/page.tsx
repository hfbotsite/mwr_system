/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount (auth-gated admin page) */
"use client";

import { collapseResends } from "@/lib/publications";
import { useCallback, useEffect, useState } from "react";


import PostPreviewModal from "@/components/PostPreviewModal";
import { ApiError, apiFetch, usePermission } from "@/lib/api";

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


const STATUS_RU: Record<string, string> = {
  approved: "одобрено",
  pending: "ожидает решения",
  published: "опубликовано",
  failed: "ошибка доставки",
  blocked: "заблокировано",
  rejected: "отклонено",
  discovered: "найден",
};

export default function ContentPage() {
  const [preview, setPreview] = useState<{
    itemId: number;
    lang: "ru" | "en";
    pubId: number;
    pubStatus: string;
  } | null>(null);
  const [items, setItems] = useState<{ total: number; items: Item[] } | null>(null);
  const [translations, setTranslations] = useState<
    { id: number; content_item_id: number; language: string; title: string }[]
  >([]);
  const [channels, setChannels] = useState<{ id: number; language: string | null }[]>([]);
  const [publications, setPublications] = useState<
    { id: number; content_item_id: number; channel_id: number; status: string }[]
  >([]);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);



  const [expenses, setExpenses] = useState<Expense[] | null>(null);
  const [expLink, setExpLink] = useState("");
  const [expAmount, setExpAmount] = useState("");
  const [expCurrency, setExpCurrency] = useState("EUR");
  const [expDate, setExpDate] = useState("");
  const [expNote, setExpNote] = useState("");

  const canManage = usePermission("content:manage");

  const load = useCallback(async () => {
    try {
      const [i, exp] = await Promise.all([
        apiFetch<{ total: number; items: Item[] }>("/api/v1/content/items"),
        apiFetch<Expense[]>("/api/v1/content/expenses"),
      ]);
      setItems(i);
      setTranslations(await apiFetch<{ items: { id: number; content_item_id: number; language: string; title: string }[] }>("/api/v1/content/translations").then((d) => d.items).catch(() => []));
      setChannels(await apiFetch<{ id: number; language: string | null }[]>("/api/v1/content/channels").catch(() => []));
      setPublications(await apiFetch<{ items: { id: number; content_item_id: number; channel_id: number; status: string }[] }>("/api/v1/content/publications").then((d) => d.items).catch(() => []));
      setExpenses(exp);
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
        <h2 className="mb-2 font-medium">Материалы</h2>
        {items && (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">ID</th><th className="py-2">Заголовок</th><th className="py-2">Заголовок EN</th><th className="py-2">Публикации (RU / EN)</th><th className="py-2">Аудитория</th>
              </tr>
            </thead>
            <tbody>
              {items.items.map((i) => {
                const pubs = collapseResends(
                  publications.filter((p) => p.content_item_id === i.id),
                );
                const enTr = translations.find(
                  (t) => t.content_item_id === i.id && t.language === "en",
                );
                const chLang = (pubId: number) =>
                  channels.find((c) => c.id === pubId)?.language?.toUpperCase() ?? "?";
                return (
                  <tr key={i.id} className="border-b">
                    <td className="py-2">{i.id}</td>
                    <td className="py-2">
                      <button
                        className="font-medium text-primary underline-offset-2 hover:underline"
                        title="Предпросмотр поста (Студия контента)"
                        onClick={() => {
                          setPreview({ itemId: i.id, lang: "ru", pubId: 0, pubStatus: "no-publication" });
                        }}
                      >
                        {i.title}
                      </button>
                    </td>
                    <td className="py-2">
                      {enTr ? (
                        <button
                          className="font-medium text-primary underline-offset-2 hover:underline"
                          title="Предпросмотр EN-перевода (Студия контента)"
                          onClick={() => {
                            setPreview({ itemId: i.id, lang: "en", pubId: 0, pubStatus: "no-publication" });
                          }}
                        >
                          {enTr.title}
                        </button>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="py-2">
                      {pubs.length === 0 && (
                        <span className="text-muted-foreground">не опубликован</span>
                      )}
                      {pubs.map((p) => (
                        <div key={p.id} className="flex items-center gap-2">
                          <span className="text-xs font-medium text-muted-foreground">
                            {chLang(p.channel_id)}:
                          </span>
                          <span>{STATUS_RU[p.status] ?? p.status}</span>
                        </div>
                      ))}
                    </td>
                    <td className="py-2">{i.audience ?? "—"}</td>
                  </tr>
                );
              })}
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
      {preview && (
        <PostPreviewModal
          itemId={preview.itemId}
          lang={preview.lang}
          pubId={preview.pubId}
          pubStatus={preview.pubStatus}
          fallbackTitle={`#${preview.itemId}`}
          onClose={() => setPreview(null)}
          onChanged={() => void load()}
        />
      )}
    </div>
  );
}
