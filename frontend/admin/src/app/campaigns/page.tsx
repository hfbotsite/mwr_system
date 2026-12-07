"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";

interface LinkRow {
  share_link_id: number;
  id?: number; // normalized from share_link_id after the fetch
  code: string;
  source: string;
  campaign: string | null;
  ad_group: string | null;
  creative: string | null;
  referrer_type: string;
  referrer_user_id: number | null;
  is_active: boolean;
  touches: number;
  leads: number;
  registered_users: number;
  cost_by_currency: Record<string, string>;
}

interface Expense {
  id: number;
  share_link_id: number;
  amount: string;
  currency: string;
  expense_date: string;
  note: string | null;
}

export default function CampaignsPage() {
  const [links, setLinks] = useState<LinkRow[] | null>(null);
  const [expenses, setExpenses] = useState<Expense[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      apiFetch<{ links: LinkRow[] }>("/api/v1/analytics/campaigns"),
      apiFetch<Expense[]>("/api/v1/content/expenses"),
    ])
      .then(([stats, exp]) => {
        // The API exposes share_link_id (not id) — normalize once so the
        // table keys and the expense join work.
        const links = stats.links.map((l) => ({ ...l, id: l.share_link_id }));
        const byId = new Map(links.map((l) => [l.id, l]));
        setLinks(links);
        setExpenses(exp.map((e) => ({ ...e, stats: byId.get(e.share_link_id) })) as Expense[]);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "error"));
  }, []);

  if (error) return <div className="text-destructive">{error}</div>;

  // Group by campaign (creative-level detail in the rows).
  const byCampaign = new Map<string, LinkRow[]>();
  for (const l of links ?? []) {
    const key = l.campaign ?? "(без кампании)";
    byCampaign.set(key, [...(byCampaign.get(key) ?? []), l]);
  }

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Campaigns (креативы и группы)</h1>
      <div className="text-sm text-muted-foreground">
        Агрегация по кампаниям; расходы — append-only в исходных валютах (D-013 interim).
      </div>
      {[...byCampaign.entries()].map(([campaign, rows]) => {
        const totalTouches = rows.reduce((acc, r) => acc + r.touches, 0);
        const totalLeads = rows.reduce((acc, r) => acc + r.leads, 0);
        const totalRegistered = rows.reduce((acc, r) => acc + r.registered_users, 0);
        return (
          <section key={campaign} className="rounded-lg border p-4">
            <h2 className="mb-2 font-medium">
              {campaign} — ссылок: {rows.length}, касания: {totalTouches}, лиды:{" "}
              {totalLeads}, зарегистрировано: {totalRegistered}
            </h2>
            <Table rows={rows} />
          </section>
        );
      })}

      {expenses && expenses.length > 0 && (
        <section className="rounded-lg border p-4">
          <h2 className="mb-2 font-medium">Расходы (по ссылкам)</h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Ссылка</th>
                <th className="py-2">Сумма</th>
                <th className="py-2">Валюта</th>
                <th className="py-2">Дата</th>
                <th className="py-2">Примечание</th>
              </tr>
            </thead>
            <tbody>
              {expenses.map((e) => (
                <tr key={e.id} className="border-b">
                  <td className="py-2">{e.share_link_id}</td>
                  <td className="py-2">{e.amount}</td>
                  <td className="py-2">{e.currency}</td>
                  <td className="py-2">{e.expense_date}</td>
                  <td className="py-2">{e.note ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </div>
  );
}

function Table({ rows }: { rows: LinkRow[] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-muted-foreground">
          <th className="py-2">Код</th>
          <th className="py-2">Источник</th>
          <th className="py-2">Группа объявлений</th>
          <th className="py-2">Креатив</th>
          <th className="py-2">Реферер</th>
          <th className="py-2">Касания</th>
          <th className="py-2">Лиды</th>
          <th className="py-2">Зарегистр.</th>
          <th className="py-2">Расход</th>
          <th className="py-2">Активна</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.id ?? r.share_link_id} className="border-b">
            <td className="py-2 font-mono">{r.code}</td>
            <td className="py-2">{r.source}</td>
            <td className="py-2">{r.ad_group ?? "—"}</td>
            <td className="py-2">{r.creative ?? "—"}</td>
            <td className="py-2">{r.referrer_type}</td>
            <td className="py-2">{r.touches}</td>
            <td className="py-2">{r.leads}</td>
            <td className="py-2">{r.registered_users}</td>
            <td className="py-2">
              {Object.entries(r.cost_by_currency)
                .map(([cur, v]) => `${cur} ${v}`)
                .join(", ") || "—"}
            </td>
            <td className="py-2">{r.is_active ? "да" : "нет"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
