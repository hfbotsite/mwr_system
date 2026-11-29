"use client";

import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";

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

interface GeoCounts {
  country_code: string;
  users: number;
}
interface Country {
  code: string;
  name_ru: string;
}

const PRIMARY = "#3056d3";

export default function DashboardPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [geo, setGeo] = useState<GeoCounts[]>([]);
  const [countryNames, setCountryNames] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const leadsChartRef = useRef<HTMLDivElement | null>(null);
  const geoChartRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    Promise.all([
      apiFetch<Stats>("/api/v1/admin/stats"),
      apiFetch<{ countries: GeoCounts[] }>("/api/v1/analytics/geo").catch(() => ({
        countries: [],
      })),
      apiFetch<Country[]>("/api/v1/countries").catch(() => []),
    ])
      .then(([statsResp, geoResp, countries]) => {
        setStats(statsResp);
        setGeo(geoResp.countries);
        setCountryNames(
          Object.fromEntries(countries.map((c) => [c.code, c.name_ru])),
        );
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "ошибка"));
  }, []);

  // Charts (Apache ECharts — fixed project stack), PlainAdmin-style cards.
  useEffect(() => {
    if (!stats) return;
    const charts: echarts.ECharts[] = [];

    if (leadsChartRef.current) {
      const leads = echarts.init(leadsChartRef.current);
      leads.setOption({
        tooltip: { trigger: "item" },
        legend: { bottom: 0, textStyle: { color: "#64738b" } },
        series: [
          {
            type: "pie",
            radius: ["55%", "78%"],
            center: ["50%", "44%"],
            itemStyle: { borderRadius: 6, borderColor: "#fff", borderWidth: 2 },
            label: { show: false },
            data: [
              { name: "Personal-лиды", value: stats.leads_personal, itemStyle: { color: PRIMARY } },
              { name: "Central-лиды", value: stats.leads_central, itemStyle: { color: "#7fb0f5" } },
            ],
          },
        ],
      });
      charts.push(leads);
    }

    if (geoChartRef.current && geo.length > 0) {
      const sorted = [...geo].sort((a, b) => b.users - a.users).slice(0, 8);
      const bar = echarts.init(geoChartRef.current);
      bar.setOption({
        grid: { left: 8, right: 16, top: 8, bottom: 8, containLabel: true },
        xAxis: {
          type: "category",
          data: sorted.map((c) => c.country_code),
          axisLine: { lineStyle: { color: "#e5e9f2" } },
          axisLabel: { color: "#64738b" },
        },
        yAxis: {
          type: "value",
          minInterval: 1,
          axisLabel: { color: "#64738b" },
          splitLine: { lineStyle: { color: "#eef1f9" } },
        },
        tooltip: {
          // Full Russian country name on hover; the axis keeps ISO codes.
          formatter: (p: { name: string; value: number }) =>
            `${countryNames[p.name] ?? p.name}: ${p.value} польз.`,
        },
        series: [
          {
            type: "bar",
            barWidth: 26,
            itemStyle: { color: PRIMARY, borderRadius: [4, 4, 0, 0] },
            data: sorted.map((c) => c.users),
          },
        ],
      });
      charts.push(bar);
    }

    const onResize = () => charts.forEach((c) => c.resize());
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      charts.forEach((c) => c.dispose());
    };
  }, [stats, geo, countryNames]);

  if (error) return <div className="text-destructive">{error}</div>;
  if (!stats) return <div className="text-muted-foreground">Загрузка…</div>;

  const statCards: { label: string; value: string | number; hint: string }[] = [
    { label: "Пользователи", value: stats.users_total, hint: "всего в системе" },
    { label: "Новые пользователи", value: stats.users_new_7d, hint: "за последние 7 дней" },
    { label: "Personal-лиды", value: stats.leads_personal, hint: "закреплены за партнёрами" },
    { label: "Central-лиды", value: stats.leads_central, hint: "общий пул" },
    {
      label: "Central-пул",
      value: stats.leads_central_unassigned ?? "—",
      hint: "не распределено",
    },
    { label: "Команды", value: stats.teams_total, hint: "всего" },
    { label: "Активные ссылки", value: stats.share_links_active, hint: "share links" },
    { label: "Консультации", value: stats.consultations_total, hint: "всего" },
  ];

  return (
    <div className="space-y-5">
      <div className="text-sm text-muted-foreground">
        Скоуп: {stats.scope === "global" ? "все данные проекта" : "ваша команда"}
      </div>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {statCards.map((card) => (
          <div
            key={card.label}
            className="rounded-lg border bg-card p-4 shadow-sm"
          >
            <div className="text-3xl font-bold text-foreground">{card.value}</div>
            <div className="mt-1 text-sm font-medium text-foreground">{card.label}</div>
            <div className="text-xs text-muted-foreground">{card.hint}</div>
          </div>
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Лиды по типам</h2>
          <div ref={leadsChartRef} className="h-72" />
        </div>
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Пользователи по странам (топ-8)</h2>
          {geo.length > 0 ? (
            <div ref={geoChartRef} className="h-72" />
          ) : (
            <div className="flex h-72 items-center justify-center text-sm text-muted-foreground">
              Данных по странам пока нет
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
