"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";

interface Audience {
  users_total: number;
  by_country: Record<string, number>;
  by_locale: Record<string, number>;
  by_intent: Record<string, number>;
  by_registration_status: Record<string, number>;
  funnel_reach: Record<string, Record<string, number>>;
}

function Table({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-muted-foreground">
          {head.map((h) => (
            <th key={h} className="py-2">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className="border-b">
            {r.map((c, j) => (
              <td key={j} className="py-2">
                {c}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function AudiencePage() {
  const [data, setData] = useState<Audience | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<Audience>("/api/v1/analytics/audience")
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : "error"));
  }, []);

  if (error) return <div className="text-destructive">{error}</div>;
  if (!data) return <div>Загрузка…</div>;

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Аудитория</h1>
      <div className="text-sm text-muted-foreground">
        Сегментация аудитории (агрегаты; скоуп: owner/analyst — все, TM — команда).
      </div>
      <div className="text-sm">Всего пользователей: {data.users_total}</div>
      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">По странам</h2>
        <Table head={["Страна", "Пользователей"]} rows={Object.entries(data.by_country)} />
      </section>
      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">По языкам</h2>
        <Table head={["Язык", "Пользователей"]} rows={Object.entries(data.by_locale)} />
      </section>
      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">По намерениям</h2>
        <Table head={["Намерение", "Пользователей"]} rows={Object.entries(data.by_intent)} />
      </section>
      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">По статусу регистрации</h2>
        <Table
          head={["Статус", "Пользователей"]}
          rows={Object.entries(data.by_registration_status)}
        />
      </section>
      {Object.entries(data.funnel_reach).map(([ftype, stages]) => (
        <section key={ftype} className="rounded-lg border p-4">
          <h2 className="mb-2 font-medium">Воронка {ftype}: достигли стадии</h2>
          <Table head={["Стадия", "Пользователей"]} rows={Object.entries(stages)} />
        </section>
      ))}
    </div>
  );
}
