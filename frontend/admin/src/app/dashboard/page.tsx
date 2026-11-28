"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";

interface Stats {
  scope: string;
  users_total: number;
  users_new_7d: number;
  leads_personal: number;
  leads_central: number;
  leads_central_unassigned: number | null;
  teams_total: number;
  share_links_active: number;
  consultations_total: number;
}

export default function DashboardPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<Stats>("/api/v1/admin/stats")
      .then(setStats)
      .catch((e) => setError(e instanceof Error ? e.message : "error"));
  }, []);

  if (error) return <div className="text-destructive">{error}</div>;
  if (!stats) return <div>Загрузка…</div>;

  const cards: [string, string | number][] = [
    ["Пользователи", stats.users_total],
    ["Новые за 7 дней", stats.users_new_7d],
    ["Personal-лиды", stats.leads_personal],
    ["Central-лиды", stats.leads_central],
    [
      "Central-пул (не распределено)",
      stats.leads_central_unassigned ?? "—",
    ],
    ["Команды", stats.teams_total],
    ["Активные ссылки", stats.share_links_active],
    ["Консультации", stats.consultations_total],
  ];

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Dashboard</h1>
      <div className="text-sm text-muted-foreground">
        Скоуп: {stats.scope === "global" ? "все данные проекта" : "ваша команда"}
      </div>
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        {cards.map(([label, value]) => (
          <div key={label} className="rounded-lg border p-4">
            <div className="text-2xl font-semibold">{value}</div>
            <div className="text-sm text-muted-foreground">{label}</div>
          </div>
        ))}
      </div>
    </div>
  );
}
